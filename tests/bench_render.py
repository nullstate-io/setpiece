#!/usr/bin/env python3
"""Render benchmarks for the showpiece models (owner: tests). Results: out/tests/bench/results.json (+ a text table).

    SETPIECE_THREADS=1 nice python3 tests/bench_render.py [--only m1911,m16] [--skip-final] [--skip-mult] [--size 600x400]

Method (read docs/BENCHMARKS.md before quoting any number):
  * Every scene is the front end's own resolved scene (setpiece.scene.resolve: hero shot, default stage / lighting / auto
    materials) for the quality preset, so the sampling settings are exactly what `setpiece render` uses.
  * The core runs with ONE thread and the result is the CPU time (user + sys, from wait4 rusage) of that process, not
    wall-clock: the machine is shared, wall-clock here measures whatever else is running. The load average is recorded per run.
  * To keep the cost down the measurement resolution is 600x400 (final: 300x200) and the render phase is scaled by pixel
    count to 1800x1200. Scene load, BVH build and light/volume/particle setup do not scale and are added unscaled.
    The denoiser and post scale by pixel count. The phase split uses the core's own wall-clock phase timers as
    fractions of the measured CPU time (one thread, so the fractions are right even when the wall-clock is inflated).
  * "est. wall on 2 idle cores" = load + bvh + (render + denoise + post) / 2: an ESTIMATE that assumes perfect 2-thread
    scaling of the pixel work, which was not measured today.
  * Adaptive sampling (standard, final) stops early on clean pixels, and the share of clean pixels is roughly
    resolution independent, so scaling by pixel count is approximately linear; mean spp actually taken is reported.
"""
import argparse, copy, json, os, resource, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "out", "tests", "bench")
MODELS = {"m1911": ["models/samples/m1911.glb"],
          "m16": [os.path.join(ROOT, "models/m16/m16.glb")],
          "camera": [os.path.join(ROOT, "models/camera_body/camera_body.glb"), os.path.join(ROOT, "models/camera_lens/camera_lens.glb")],
          "bust_a": [os.path.join(ROOT, "models/bust_a/bust_a.glb")]}
TARGET = (1800, 1200)


def core_path():
    c = os.environ.get("SETPIECE_CORE")
    if c: return c
    for p in ("build/tests/setpiece_core", "build/setpiece_core"):
        if os.path.exists(os.path.join(ROOT, p)): return os.path.join(ROOT, p)
    sys.exit("bench_render: no core binary")


def load():
    return ["%.2f" % x for x in os.getloadavg()]   # Linux and macOS (was /proc/loadavg)


def run_core(cmd, js, extra=()):
    env = dict(os.environ, SETPIECE_THREADS="1")
    la = load(); t = time.time()
    p = subprocess.Popen(["nice", core_path(), cmd, js] + list(extra), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
    err = p.stderr.read().decode("utf8", "replace")
    _, status, ru = os.wait4(p.pid, 0)
    return {"rc": os.waitstatus_to_exitcode(status), "cpu": ru.ru_utime + ru.ru_stime, "wall": time.time() - t, "load": la, "stderr": err[-300:], "maxrss_mb": ru.ru_maxrss / 1024.0}


def measure(name, scene, tag, scale_to=TARGET):
    """Render a resolved core scene with 1 thread; return CPU-second phases scaled to `scale_to` pixels."""
    sc = copy.deepcopy(scene); prefix = os.path.join(OUT, "%s_%s" % (name, tag))
    sc["output"] = {"image": prefix + ".png", "prefix": prefix, "stats": prefix + ".stats.json"}
    sc["render"]["threads"] = 1
    js = prefix + ".core.json"
    with open(js, "w") as f: json.dump(sc, f)
    r = run_core("render", js)
    if r["rc"] != 0: return {"error": r["stderr"], "rc": r["rc"]}
    st = json.load(open(prefix + ".stats.json"))
    w, h = st["width"], st["height"]
    tl, tb, tr, tp = st["time_load"], st["time_bvh"], st["time_render"], st["time_post"]
    tot = max(tl + tb + tr + tp, 1e-9); k = r["cpu"] / tot           # wall-clock phase timers -> CPU seconds
    px = (scale_to[0] * scale_to[1]) / float(w * h)
    out = {"measured_size": [w, h], "target_size": list(scale_to), "pixel_scale": round(px, 3), "triangles": st["triangles"], "mean_spp": st["mean_spp"], "spp_setting": sc["render"].get("spp"),
           "max_depth": sc["render"].get("max_depth"), "adaptive": sc["render"].get("adaptive", 0), "rays": st["rays"],
           "cpu_total_measured": round(r["cpu"], 2), "wall_measured": round(r["wall"], 2), "load": r["load"], "maxrss_mb": round(r["maxrss_mb"]),
           "cpu_load": round(tl * k, 2), "cpu_bvh": round(tb * k, 2), "cpu_render_measured": round(tr * k, 2), "cpu_post_measured": round(tp * k, 2),
           "mrays_per_cpu_s": round(st["rays"] / max(tr * k, 1e-9) * 1e-6, 3)}
    out["cpu_render_scaled"] = round(tr * k * px, 1); out["cpu_post_scaled"] = round(tp * k * px, 1)
    out["cpu_total_scaled"] = round(out["cpu_load"] + out["cpu_bvh"] + out["cpu_render_scaled"] + out["cpu_post_scaled"], 1)
    out["est_wall_2_idle_cores"] = round(out["cpu_load"] + out["cpu_bvh"] + (out["cpu_render_scaled"] + out["cpu_post_scaled"]) / 2, 1)
    return out


def resolved(files, quality, size, shot="hero"):
    from setpiece import scene as SC
    spec = {"subject": files if len(files) > 1 else files[0], "shot": shot, "quality": quality, "size": list(size), "qa": False, "seed": 1,
            "output": os.path.join(OUT, "tmp.png"), "view": {"prepass": False}}
    t = os.times(); res = SC.resolve(spec, ROOT); t2 = os.times()
    return res["core"], (t2.user + t2.system + t2.children_user + t2.children_system) - (t.user + t.system + t.children_user + t.children_system)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--only", default=""); ap.add_argument("--skip-final", action="store_true"); ap.add_argument("--skip-mult", action="store_true")
    ap.add_argument("--skip-models", action="store_true"); ap.add_argument("--only-final", action="store_true"); ap.add_argument("--skip-denoise", action="store_true"); ap.add_argument("--size", default="600x400")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    W, H = [int(x) for x in a.size.split("x")]
    rpath = os.path.join(OUT, "results.json")
    R = json.load(open(rpath)) if os.path.exists(rpath) else {}
    R.setdefault("models", {}); R.setdefault("multipliers", {}); R.setdefault("denoise", {})
    R["meta"] = {"core": core_path(), "threads": 1, "date_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "nproc": os.cpu_count(), "target": list(TARGET)}
    def save():
        with open(rpath, "w") as f: json.dump(R, f, indent=1)
    names = [n for n in MODELS if not a.only or n in a.only.split(",")]
    if not a.skip_models:
        for name in names:
            if not all(os.path.exists(p) for p in MODELS[name]): print("skip", name, "(model missing)"); continue
            for q in ("draft", "standard", "final"):
                if q == "final" and a.skip_final: continue
                if a.only_final and q != "final": continue
                # draft renders at half resolution by design (900x600 for an 1800x1200 request): resolve at full size and let the preset scale
                size = (W, H) if q != "final" else (W // 2, H // 2)
                try:
                    core, t_res = resolved(MODELS[name], q, size)
                except Exception as e:
                    R["models"].setdefault(name, {})[q] = {"error": "resolve failed: %s" % e}; print(name, q, "resolve failed:", e); save(); continue
                tgt = (TARGET[0] // 2, TARGET[1] // 2) if q == "draft" else TARGET
                m = measure(name, core, q, tgt); m["cpu_frontend_resolve"] = round(t_res, 2)
                R["models"].setdefault(name, {})[q] = m; save()
                print(name, q, json.dumps({k: m.get(k) for k in ("measured_size", "triangles", "mean_spp", "cpu_load", "cpu_bvh", "cpu_render_measured", "mrays_per_cpu_s", "cpu_total_scaled", "est_wall_2_idle_cores", "load", "error")}), flush=True)
    if not a.skip_mult and os.path.exists(MODELS["m1911"][0]):
        # cost multipliers: the m1911 `standard` scene at 300x200, fixed 16 spp (adaptive off so the sample count is identical)
        core, _ = resolved(MODELS["m1911"], "standard", (300, 200))
        core["render"].update(adaptive=0, min_spp=16, spp=16, denoise="none")
        def variant(fn):
            s = copy.deepcopy(core); fn(s); return s
        def all_mats(s, **kw):
            for m in s["materials"]:
                if m.get("name", "").startswith(("stage", "floor", "backdrop", "sweep", "paper", "seamless")) or m.get("shadow_catcher"): continue
                m.update(kw)
        HEAVY = [{"type": "brushed_metal"}, {"type": "edge_wear", "amount": 0.7}, {"type": "scratches", "density": 0.6}, {"type": "dust", "amount": 0.5}, {"type": "grime", "amount": 0.5}, {"type": "fingerprints", "amount": 0.5}]
        def strip(s):
            for m in s["materials"]: m.pop("procs", None)
        V = {"baseline (front-end materials)": lambda s: None,
             "no procedural layers": strip,
             "heavy procedural stack (6 layers incl. edge_wear, dust, grime)": lambda s: all_mats(s, procs=HEAVY),
             "dielectric subject, no layers (reference for the next four rows)": lambda s: (strip(s), all_mats(s, metallic=0.0, roughness=0.4, base=[0.7, 0.6, 0.5])),
             "subsurface on every subject material": lambda s: (strip(s), all_mats(s, metallic=0.0, roughness=0.4, base=[0.7, 0.6, 0.5], subsurface=1.0, sss_radius=[0.01, 0.006, 0.004])),
             "glass subject, transmission_depth 4": lambda s: (strip(s), all_mats(s, transmission=1.0, roughness=0.0, metallic=0.0, ior=1.5), s["render"].update(transmission_depth=4, max_depth=6)),
             "glass subject, transmission_depth 12": lambda s: (strip(s), all_mats(s, transmission=1.0, roughness=0.0, metallic=0.0, ior=1.5), s["render"].update(transmission_depth=12, max_depth=12)),
             "glass subject, transmission_depth 32": lambda s: (strip(s), all_mats(s, transmission=1.0, roughness=0.0, metallic=0.0, ior=1.5), s["render"].update(transmission_depth=32, max_depth=32)),
             "homogeneous fog (haze)": lambda s: s.setdefault("volumes", []).append({"type": "fog", "density": 0.3, "albedo": 0.9}),
             "noisy fog + procedural plume grid": lambda s: s.setdefault("volumes", []).extend([{"type": "fog", "density": 0.3, "albedo": 0.9, "noise_amount": 0.6, "noise_scale": 0.3},
                                                                                                 {"type": "procedural", "shape": "plume", "center": [0, 0, 0], "size": 0.3, "density": 12, "resolution": 64}])}
        base_cpu = None; diel_cpu = None; R["multipliers"] = {}
        for label, fn in V.items():
            m = measure("mult", variant(fn), "v%d" % len(R["multipliers"]), (300, 200))
            if "error" in m: R["multipliers"][label] = m; print(label, "ERROR", m["error"][-100:]); continue
            cpu = m["cpu_render_measured"]
            if base_cpu is None: base_cpu = cpu
            if label.startswith("dielectric subject"): diel_cpu = cpu
            ref = diel_cpu if (label.startswith("subsurface") or label.startswith("glass")) else base_cpu
            R["multipliers"][label] = {"cpu_render": cpu, "x_baseline": round(cpu / base_cpu, 2), "x_reference": round(cpu / ref, 2), "mrays_per_cpu_s": m["mrays_per_cpu_s"], "rays": m["rays"], "load": m["load"]}
            print("mult %-66s %6.2fs  x%.2f of baseline, x%.2f of its reference" % (label, cpu, cpu / base_cpu, cpu / ref), flush=True); save()
    if not a.skip_mult and not a.skip_denoise and os.path.exists(MODELS["m1911"][0]):
        # denoisers on the 600x400 standard frame of the m1911 (integrate once, then time each mode)
        core, _ = resolved(MODELS["m1911"], "standard", (W, H))
        prefix = os.path.join(OUT, "dn"); core["output"] = {"image": prefix + ".png", "prefix": prefix, "stats": prefix + ".stats.json"}; core["render"]["threads"] = 1
        px = TARGET[0] * TARGET[1] / float(W * H)
        for mode in ("light", "auto", "strong"):
            core["render"]["denoise"] = mode
            with open(prefix + ".json", "w") as f: json.dump(core, f)
            if mode == "light":
                r = run_core("integrate", prefix + ".json")
                if r["rc"] != 0: break
            r = run_core("denoise", prefix + ".json")
            R["denoise"]["builtin " + mode] = {"cpu_measured": round(r["cpu"], 2), "cpu_scaled_1800x1200": round(r["cpu"] * px, 1), "measured_size": [W, H], "load": r["load"], "note": "includes process start + AOV load"}
            print("denoise", mode, R["denoise"]["builtin " + mode], flush=True); save()
        try:
            from setpiece import denoise_oidn as O
            if O.available():
                t = os.times(); la = load(); O.denoise(prefix, threads=1); t2 = os.times()
                cpu = (t2.user + t2.system) - (t.user + t.system)
                R["denoise"]["OIDN (1 thread)"] = {"cpu_measured": round(cpu, 2), "cpu_scaled_1800x1200": round(cpu * px, 1), "measured_size": [W, H], "load": la, "note": "in-process; includes model load on first call"}
            else:
                R["denoise"]["OIDN"] = {"note": "not available: %s" % O.why_unavailable()}
            print("denoise oidn", R["denoise"].get("OIDN (1 thread)") or R["denoise"].get("OIDN"), flush=True)
        except Exception as e:
            R["denoise"]["OIDN"] = {"note": "failed: %s" % e}
        save()
    print("results:", rpath)


if __name__ == "__main__":
    main()
