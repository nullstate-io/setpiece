"""`setpiece doctor`: verify an installation and describe the machine.

    python3 -m setpiece doctor [--json] [--no-smoke] [--out-dir DIR]

stdout = one JSON object (the CLI contract; `--json` is accepted for explicitness and silences the summary),
stderr = a human-readable summary. Exit code 0 when every required check passes, 1 otherwise.

Reports: core binary (path, how it was found, build flags), CPU features, required and optional Python modules (and what
is lost without each optional one), optional Setpiece modules and data files, a ~2 second smoke render with timing and
Mrays/s, write permission of the output directory, ffmpeg.
"""
import json, os, platform, shutil, subprocess, sys, tempfile, time

# (import name, pip name, required, what is lost without it)
PY_DEPS = [
    ("numpy", "numpy", True, "required: scene resolution, framing, AOV handling"),
    ("PIL", "Pillow", True, "required: contact sheets, image statistics, MCP image previews"),
    ("yaml", "pyyaml", False, "YAML scene files cannot be read (JSON scenes are unaffected)"),
    ("cv2", "opencv-python-headless", False, "setpiece.qa cannot load: renders work, but there is NO image QA / auto-fix pass and `setpiece check` is unavailable"),
    ("trimesh", "trimesh", False, "the `sets` library (built 3D environments) and mesh-based particle emitters are unavailable; stages still work"),
    ("scipy", "scipy", False, "the model generators (setpiece.sculpt, setpiece.meshsculpt) are unavailable; rendering existing GLBs is unaffected"),
    ("skimage", "scikit-image", False, "marching-cubes meshing in the model generators is unavailable; rendering is unaffected"),
    ("oidn", "oidn", False, "no Intel Open Image Denoise: the built-in denoiser is used (fine for drafts; standard/final renders are a little softer or grainier)"),
]
CPU_FLAGS = ["sse2", "sse4_2", "avx", "avx2", "fma", "bmi2", "avx512f", "neon", "asimd", "sve"]


def _sysctl(*names):
    """Values of the given sysctl names (macOS / BSD), '' for a name that does not exist."""
    vals = []
    for n in names:
        try:
            vals.append(subprocess.run(["sysctl", "-n", n], capture_output=True, text=True, timeout=5).stdout.strip())
        except Exception:
            vals.append("")
    return vals


def _cpu_info_macos():
    """macOS has no /proc/cpuinfo: the chip name and the SIMD features come from sysctl.
    Apple silicon: hw.optional.arm.* (AdvSIMD is NEON); Intel Macs: machdep.cpu.features / leaf7_features."""
    out = {}
    model, pcores, ecores = _sysctl("machdep.cpu.brand_string", "hw.perflevel0.physicalcpu", "hw.perflevel1.physicalcpu")
    if model:
        out["model"] = model
    if pcores.isdigit() and ecores.isdigit():
        out["core_types"] = {"performance": int(pcores), "efficiency": int(ecores)}
    if platform.machine() == "arm64":
        names = [("neon", "hw.optional.arm.AdvSIMD"), ("neon", "hw.optional.neon"), ("fp16", "hw.optional.arm.FEAT_FP16"),
                 ("dotprod", "hw.optional.arm.FEAT_DotProd"), ("i8mm", "hw.optional.arm.FEAT_I8MM"),
                 ("sve", "hw.optional.arm.FEAT_SVE"), ("sme", "hw.optional.arm.FEAT_SME")]
        feats = []
        for (f, _), v in zip(names, _sysctl(*[n for _, n in names])):
            if v == "1" and f not in feats:
                feats.append(f)
        out["features"] = feats or ["neon"]      # every arm64 CPU has NEON (Advanced SIMD)
    else:
        feats = " ".join(_sysctl("machdep.cpu.features", "machdep.cpu.leaf7_features")).lower().split()
        out["features"] = [f for f in CPU_FLAGS if f in feats or f.replace("_", ".") in feats]
    return out


def cpu_info():
    out = {"machine": platform.machine(), "cores": os.cpu_count(), "model": "", "features": []}
    try:
        with open("/proc/cpuinfo") as f:
            txt = f.read()
        flags = set()
        for line in txt.splitlines():
            k, _, v = line.partition(":")
            k = k.strip().lower()
            if k == "model name" and not out["model"]:
                out["model"] = v.strip()
            elif k in ("flags", "features") and not flags:
                flags = set(v.split())
        out["features"] = [f for f in CPU_FLAGS if f in flags]
    except OSError:
        if platform.system() == "Darwin":
            out.update(_cpu_info_macos())
    return out


def core_info():
    from . import core
    exe = core.core_path()
    via = getattr(core, "core_source", lambda: "env SETPIECE_CORE" if os.environ.get("SETPIECE_CORE") else "<repo>/build")()
    info = {"path": exe, "found_via": via, "exists": os.path.isfile(exe), "executable": os.path.isfile(exe) and os.access(exe, os.X_OK)}
    if info["exists"]:
        st = os.stat(exe)
        info["size_bytes"] = st.st_size
        info["built"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))
    build = None
    for cand in (exe + ".buildinfo.json", os.path.join(os.path.dirname(exe), "BUILD_INFO.json")):
        build = core.load_json(cand)
        if isinstance(build, dict):
            build["source"] = cand
            if info["exists"] and os.path.getmtime(cand) + 5 < os.path.getmtime(exe):
                build["stale"] = "the binary is newer than this record (rebuilt with `make -C core` directly?)"
            break
    if not isinstance(build, dict):
        build = {"source": "unknown: no build record next to the binary (built with `make -C core` directly)"}
        mk = os.path.join(core.ROOT, "core", "Makefile")
        try:
            with open(mk) as f:
                for line in f:
                    if line.startswith("CFLAGS") and "=" in line:
                        build["makefile_default_cflags"] = line.split("=", 1)[1].strip()
                        break
        except OSError:
            pass
    info["build"] = build
    return info


def build_hint():
    from . import core
    if hasattr(core, "build_hint"):
        return core.build_hint()
    return "run `make -C core` in %s (or ./install.sh), or set SETPIECE_CORE to an existing setpiece_core binary" % core.ROOT


def _writable(d):
    """Can files be created in d (or, when d does not exist yet, can d be created)? -> (ok, detail)"""
    d = os.path.abspath(d)
    probe = d
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return False, "%s: no existing parent directory" % d
        probe = parent
    try:
        fd, p = tempfile.mkstemp(prefix=".setpiece_write_test_", dir=probe)
        os.close(fd)
        os.remove(p)
    except OSError as e:
        return False, "%s: cannot write in %s (%s)" % (d, probe, e)
    return True, d if probe == d else "%s (does not exist yet; %s is writable)" % (d, probe)


def smoke_render(seconds=2.0):
    """A box on a floor under one area light, time-limited to about `seconds`. -> dict"""
    from . import core
    tmp = tempfile.mkdtemp(prefix="setpiece_doctor_")
    out = {"ok": False}
    try:
        sc = {"render": {"width": 320, "height": 214, "spp": 256, "min_spp": 8, "adaptive": 0, "max_depth": 4, "threads": core.threads(), "time_limit": seconds, "denoise": "none"},
              "camera": {"pos": [2.2, -2.6, 1.6], "target": [0, 0, 0.4], "fov": 30},
              "primitives": [{"type": "box", "pos": [0, 0, 0.5], "size": [1, 1, 1], "material": "m"}, {"type": "plane", "pos": [0, 0, 0], "size": [20, 20], "material": "f"}],
              "materials": [{"name": "m", "base": [0.7, 0.2, 0.1]}, {"name": "f", "base": [0.4, 0.4, 0.4]}],
              "lights": [{"type": "rect", "pos": [2, -2, 3], "target": [0, 0, 0.5], "size": [1.5, 1.5], "power": 300}],
              "env": {"type": "color", "color": [0.2, 0.2, 0.2]}, "output": {"image": os.path.join(tmp, "s.png"), "stats": os.path.join(tmp, "s.json")}}
        p = os.path.join(tmp, "s.core.json")
        with open(p, "w") as f:
            json.dump(sc, f)
        rc, err, dt = core.run("render", p, quiet=True, timeout=120)
        img = os.path.join(tmp, "s.png")
        st = core.load_json(os.path.join(tmp, "s.json"), {}) or {}
        out.update({"seconds": round(dt, 2), "threads": core.threads(), "size": [320, 214], "exit_code": rc})
        if rc == 0 and os.path.isfile(img) and os.path.getsize(img) > 200:
            out.update({"ok": True, "mrays_per_s": st.get("mrays_per_s"), "mean_spp": st.get("mean_spp"), "coverage": st.get("coverage"),
                        "mean_luminance": st.get("mean_luminance"), "trace_seconds": st.get("time_render")})
            lum = st.get("mean_luminance")
            if isinstance(lum, (int, float)) and not (0.001 < lum < 50):
                out.update({"ok": False, "error": "smoke image has implausible mean luminance %s" % lum})
        elif rc in (-4, 132):
            out["error"] = ("illegal instruction: this setpiece_core was built for a different CPU (-march=native on another machine). "
                            "Rebuild here with ./install.sh, or portably with SETPIECE_PORTABLE=1 ./install.sh")
        else:
            out["error"] = (err or "setpiece_core exited with %d" % rc).strip()[-300:]
    except Exception as e:
        out["error"] = str(e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def collect(out_dir=None, smoke=True):
    from . import core, __version__
    t0 = time.time()
    checks = []

    def add(name, ok, detail="", required=True, **extra):
        checks.append(dict({"check": name, "ok": bool(ok), "required": required, "detail": detail}, **extra))

    add("python", sys.version_info >= (3, 9), "%s (%s)" % (platform.python_version(), sys.executable) + ("" if sys.version_info >= (3, 9) else ": Python >= 3.9 is required"))
    ci = core_info()
    add("core_binary", ci["executable"], "%s (found via %s)" % (ci["path"], ci["found_via"]) if ci["executable"] else "missing: %s. Fix: %s" % (ci["path"], build_hint()))
    b = ci["build"]
    flags = b.get("cflags") or b.get("makefile_default_cflags") or ""
    add("core_build", True, ("%s %s" % (b.get("cc", ""), flags)).strip() + (" [portable]" if b.get("portable") else "") +
        ("" if b.get("cflags") else " (assumed from core/Makefile; no build record)") + (" [%s]" % b["stale"] if b.get("stale") else ""), False)
    cpu = cpu_info()
    ct = cpu.get("core_types")
    cores = "%s cores" % cpu["cores"] + (" (%d performance + %d efficiency)" % (ct["performance"], ct["efficiency"]) if ct else "")
    add("cpu", True, "%s, %s, %s; features: %s" % (cpu["model"] or "unknown CPU", cpu["machine"], cores, " ".join(cpu["features"]) or "unknown"), False)
    if cpu["machine"] in ("arm64", "aarch64"):
        if "SETPIECE_NO_NEON" in flags:
            add("cpu_simd", True, "ARM64, built with -DSETPIECE_NO_NEON: the BVH and noise use their portable C paths (slower, still correct)", False)
        else:
            add("cpu_simd", True, "ARM64: the BVH traversal and the noise use their NEON kernels", False)
    if "-march=native" in flags and cpu["machine"] in ("x86_64", "AMD64") and cpu["features"] and "avx2" not in cpu["features"]:
        add("cpu_simd", True, "no AVX2 on this CPU: the BVH uses its SSE2 / scalar paths (slower, still correct)", False)
    procs = core.procs() if ci["executable"] else []
    add("core_procs", len(procs) > 0, "%d procedural layers" % len(procs))
    deps = {}
    for mod, pipname, req, lost in PY_DEPS:
        try:
            if mod == "oidn":   # a plain `import oidn` can fail on its bundled TBB; setpiece.denoise_oidn preloads it
                import importlib.util
                if importlib.util.find_spec("oidn") is None:
                    raise ImportError("No module named 'oidn'")
                from . import denoise_oidn
                if not denoise_oidn.available():
                    raise ImportError("oidn is installed but does not load: " + denoise_oidn.why_unavailable())
                m = None
            else:
                m = __import__(mod)
            ver = str(getattr(m, "__version__", "") or "")
            deps[mod] = {"ok": True, "version": ver, "pip": pipname, "required": req}
            add("python_" + mod, True, ver, req)
        except Exception as e:
            deps[mod] = {"ok": False, "pip": pipname, "required": req, "error": str(e), "without_it": lost}
            if mod == "oidn" and "does not load" in str(e):   # installed, so "pip install oidn" would be the wrong advice
                add("python_" + mod, False, "%s. %s" % (lost, e), req)
            else:
                add("python_" + mod, False, "%s. pip install %s" % (lost, pipname), req)
    try:
        from . import scene as SC, materials as M, glb
        for mod in ("rigs", "qa", "autofix", "particles", "volumes", "sets", "denoise_oidn"):
            m = SC._try_import(mod)
            detail = ""
            if m is not None and mod == "denoise_oidn":
                try:
                    detail = "available" if m.available() else "present, but OIDN itself is not usable: built-in denoiser used"
                except Exception as e:
                    detail = str(e)
            add("module_setpiece." + mod, m is not None, detail or ("" if m is not None else "not present: built-in fallback used"), False)
        for f in ("envs.json", "looks.json"):
            have = os.path.isfile(os.path.join(core.DATA, f))
            add("data_" + f, have, "" if have else "missing: built-in presets used", False)
        lib = M.library()
        add("material_library", len(lib) > 0, "%d presets from %s" % (len(lib), sorted({str(e.get("source")) for e in lib.values()})))
        models = glb.available_models()
        add("models", True, ", ".join(models) or "none bundled (the showcase models are a separate archive); pass your own .glb paths", False)
    except Exception as e:
        add("setpiece_python_package", False, "setpiece.scene failed to import: %s" % e)
    ff = shutil.which("ffmpeg")
    ffv = ""
    if ff:
        try:
            ffv = subprocess.run([ff, "-version"], capture_output=True, text=True, timeout=10).stdout.splitlines()[0][:60]
        except Exception:
            pass
    add("ffmpeg", ff is not None, "%s (%s)" % (ff, ffv) if ff else "missing: turntables keep their PNG frames but no mp4/gif is encoded", False)
    od = out_dir or os.environ.get("SETPIECE_OUT") or os.path.join(os.getcwd(), "out")
    ok_w, detail_w = _writable(od)
    add("output_dir_writable", ok_w, detail_w)
    sm = None
    if smoke and ci["executable"]:
        sm = smoke_render()
        add("smoke_render", sm["ok"], "%.2f s wall, %s threads, %.1f spp at 320x214, %.2f Mrays/s" % (sm["seconds"], sm["threads"], sm.get("mean_spp") or 0, sm.get("mrays_per_s") or 0)
            if sm["ok"] else sm.get("error", "failed"))
    elif smoke:
        add("smoke_render", False, "skipped: no core binary")
    ok = all(c["ok"] for c in checks if c["required"])
    return {"ok": ok, "version": __version__, "seconds": round(time.time() - t0, 2),
            "platform": {"system": platform.system(), "release": platform.release(), "machine": platform.machine(), "python": platform.python_version()},
            "core": ci, "cpu": cpu, "python_modules": deps, "smoke_render": sm, "output_dir": os.path.abspath(od), "ffmpeg": ff, "checks": checks}


def format_text(rep):
    lines = ["setpiece doctor: Setpiece %s on %s %s, Python %s" % (rep["version"], rep["platform"]["system"], rep["platform"]["machine"], rep["platform"]["python"])]
    for c in rep["checks"]:
        mark = "ok  " if c["ok"] else ("FAIL" if c["required"] else "--  ")
        lines.append("  [%s] %-24s %s" % (mark, c["check"], c["detail"]))
    missing = [c["check"] for c in rep["checks"] if not c["ok"] and c["required"]]
    lines.append("RESULT: %s (%.1f s)%s" % ("OK" if rep["ok"] else "PROBLEMS: " + ", ".join(missing), rep["seconds"],
                                             "" if rep["ok"] else "\n  see docs/INSTALL.md (Troubleshooting)"))
    return "\n".join(lines)


def run(json_only=False, smoke=True, out_dir=None):
    rep = collect(out_dir=out_dir, smoke=smoke)
    if not json_only:
        sys.stderr.write(format_text(rep) + "\n")
    return rep, 0 if rep["ok"] else 1


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(prog="setpiece doctor")
    ap.add_argument("--json", action="store_true"); ap.add_argument("--no-smoke", action="store_true"); ap.add_argument("--out-dir")
    a = ap.parse_args()
    rep, code = run(a.json, not a.no_smoke, a.out_dir)
    sys.stdout.write(json.dumps(rep, separators=(",", ":"), default=str) + "\n")
    sys.exit(code)
