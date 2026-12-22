"""Apply the machine-usable fixes of a `setpiece.qa.analyze` report to a RESOLVED core scene.

    new_scene, rerender = setpiece.autofix.apply(resolved_scene, report)
    rerender: "none"  nothing changed
              "post"  only scene["post"] changed -> `setpiece_core post scene.json` re-tonemaps the saved AOVs (milliseconds)
              "full"  camera / lights / materials / sampling / geometry changed -> `setpiece_core render scene.json`

Loop: render -> qa.analyze -> autofix.apply -> re-render, until report["ok"] or rerender == "none" (<= 3 rounds is typical).
Every change is recorded in new_scene["_autofix_log"] (the core ignores unknown keys). Repeated corrections of the same
kind are damped (an exposure step is halved for every consecutive sign reversal after the first, camera dolly steps are
halved when the dolly direction keeps flipping, each action kind is skipped after `MAX_REPEATS`), so the loop cannot oscillate.
The input scene is never modified. Fix actions are documented in docs/QA.md.
"""
import copy, math
import numpy as np
from . import imgstats as ims

MAX_REPEATS = {"exposure_ev": 6, "contrast": 2, "post_gain": 2, "set_camera": 6, "set_focus": 4, "scale_light": 3, "separate": 3,
               "increase_samples": 4, "snap_to_floor": 3, "set_render": 3, "add_light": 1}
EXPOSURE_LIMIT_EV = 5.0      # beyond this |post.exposure| the correction is moved into the light powers instead
RANK = {"none": 0, "post": 1, "full": 2}
BIG_MOVE = ("RENDER_EMPTY", "VIEW_CAMERA_BELOW_FLOOR", "VIEW_CAMERA_INSIDE", "VIEW_WRONG_SIDE", "VIEW_SUBJECT_OCCLUDED", "VIEW_FROM_BELOW", "VISIBILITY_MUST_SEE_HIDDEN")


def _sign(x):
    return 1 if x > 0 else -1 if x < 0 else 0


def _scale_all_lights(sc, f):
    for l in sc.get("lights", []) or []:
        for k in ("power", "irradiance"):
            if k in l:
                l[k] = float(l[k]) * f
    env = sc.get("env")
    if isinstance(env, dict):
        env["strength"] = float(env.get("strength", 1.0)) * f
    for m in sc.get("materials", []) or []:
        if m.get("emission") and any(m["emission"]):
            m["emission_strength"] = float(m.get("emission_strength", 1.0)) * f


def _scale_colour(col, f, lo, hi):
    """Scale a colour by one factor for all channels, reduced so the brightest channel stops at `hi`. Clamping the
    channels one by one would change the hue (dark brown wood x 8 came out yellow)."""
    if f > 1:
        f = max(1.0, min(f, hi / max(max(float(c) for c in col), 1e-6)))
    return [round(float(min(max(hi, float(c)), max(lo, float(c) * f))), 5) for c in col]


def _rotate_rig(sc, pivot, deg):
    """Rotate lights and stage primitives about the vertical axis through `pivot` by `deg` of azimuth (0 = -Y, + toward +X),
    so the lighting design and the backdrop stay where they were relative to the camera after an orbit."""
    c, s_ = math.cos(math.radians(deg)), math.sin(math.radians(deg))

    def rot(p, about=True):
        x, y = (p[0] - pivot[0], p[1] - pivot[1]) if about else (p[0], p[1])
        xr, yr = x * c - y * s_, x * s_ + y * c
        return [xr + pivot[0], yr + pivot[1], p[2]] if about else [xr, yr, p[2]]
    for l in sc.get("lights", []) or []:
        for k in ("pos", "target"):
            if isinstance(l.get(k), list) and len(l[k]) == 3:
                l[k] = rot(l[k])
        if isinstance(l.get("dir"), list) and len(l["dir"]) == 3:
            l["dir"] = rot(l["dir"], False)
    for pr in sc.get("primitives", []) or []:
        if pr.get("type", "plane") in ("plane", "cyc"):
            if isinstance(pr.get("pos"), list) and len(pr["pos"]) == 3:
                pr["pos"] = rot(pr["pos"])
            pr["yaw"] = float(pr.get("yaw", 0) or 0) + deg


def _find_light(sc, name):
    ls = sc.get("lights", []) or []
    if isinstance(name, int):
        return ls[name] if 0 <= name < len(ls) else None
    for l in ls:
        if l.get("name", l.get("type")) == name:
            return l
    return None


def apply(resolved_scene, report):
    sc = copy.deepcopy(resolved_scene)
    log = list(sc.get("_autofix_log", []))
    rnd = 1 + max([e.get("round", 0) for e in log] + [0])
    prev = {}
    for e in log:
        if not e.get("skipped"):
            prev.setdefault(e["action"], []).append(e)
    done = set(); rerender = "none"
    # a camera move that changes what is in frame invalidates image-based light/exposure fixes: defer them one round
    big_move = any(i.get("fix") and i["fix"].get("action") == "set_camera" and i.get("code") in BIG_MOVE and i.get("severity") != "info" for i in report.get("issues", []))
    W = int(sc.get("render", {}).get("width", 0) or 0); H = int(sc.get("render", {}).get("height", 0) or 0)
    old_cam = copy.deepcopy(sc.get("camera", {}))
    pending_focus = None; pending_dz = 0.0

    def record(action, code, detail, level, skipped=None):
        nonlocal rerender
        e = {"round": rnd, "action": action, "code": code, "detail": detail}
        if skipped:
            e["skipped"] = skipped
        else:
            if RANK[level] > RANK[rerender]:
                rerender = level
        log.append(e)

    relight = any(i.get("fix") and i["fix"].get("action") in ("separate", "scale_light", "add_light") and i.get("severity") != "info" for i in report.get("issues", []))
    for iss in report.get("issues", []):
        fix = iss.get("fix")
        if not fix or iss.get("severity") == "info":
            continue
        act = fix.get("action"); code = iss.get("code")
        if act in done:
            continue
        if big_move and act in ("exposure_ev", "contrast", "post_gain", "separate", "scale_light"):
            done.add(act); record(act, code, {}, "none", "deferred: the camera is being moved to a different view this round"); continue
        if act == "contrast" and any(i.get("fix") and i["fix"].get("action") == "set_camera" for i in report.get("issues", [])):
            done.add(act); record(act, code, {}, "none", "deferred: the framing is being changed this round"); continue
        if relight and act in ("exposure_ev", "contrast") and code not in ("EXPOSURE_BLOWN",):
            done.add(act); record(act, code, {}, "none", "deferred: lights/backdrop are being changed this round, exposure is re-measured after"); continue
        hist = prev.get(act, [])
        if len(hist) >= MAX_REPEATS.get(act, 3):
            done.add(act); record(act, code, {}, "none", "already applied %d times: needs a manual change (see hint)" % len(hist)); continue
        done.add(act)
        try:
            if act == "exposure_ev":
                d = float(fix.get("delta_ev", 0))
                seq = [float(h["detail"].get("delta_ev", 0)) for h in hist] + [d]
                alt = 0     # trailing run of sign reversals: +,-,+,- ... One reversal is a normal overshoot correction (full step),
                for a_, b_ in zip(seq[::-1], seq[-2::-1]):   # every further consecutive reversal halves the step
                    if _sign(a_) * _sign(b_) < 0:
                        alt += 1
                    else:
                        break
                d *= 0.5 ** max(0, alt - 1)
                d = max(-8.0, min(8.0, d))
                if abs(d) < 0.03:
                    record(act, code, {"delta_ev": d}, "none", "below 0.03 EV"); continue
                post = sc.setdefault("post", {})
                cur = float(post.get("exposure", 0) or 0)
                if abs(cur + d) > EXPOSURE_LIMIT_EV:
                    _scale_all_lights(sc, 2.0 ** d)
                    record(act, code, {"delta_ev": round(d, 4), "applied_to": "light power x%.4g (post.exposure would exceed %.0f EV)" % (2.0 ** d, EXPOSURE_LIMIT_EV)}, "full")
                else:
                    post["exposure"] = round(cur + d, 4)
                    record(act, code, {"delta_ev": round(d, 4), "post_exposure": post["exposure"]}, "post")
            elif act == "contrast":
                post = sc.setdefault("post", {})
                post["contrast"] = round(min(2.0, float(post.get("contrast", 1) or 1) * float(fix.get("factor", 1))), 4)
                record(act, code, {"post_contrast": post["contrast"]}, "post")
            elif act == "post_gain":
                post = sc.setdefault("post", {}); g0 = post.get("gain", [1, 1, 1]); g = fix.get("gain", [1, 1, 1])
                k = 0.5 ** len(hist)
                post["gain"] = [round(float(a) * float(b) ** k, 4) for a, b in zip(g0, g)]
                record(act, code, {"post_gain": post["gain"]}, "post")
            elif act == "set_camera":
                cam = sc.setdefault("camera", {}); new = dict(fix.get("camera", {}))
                if hist and "pos" in new and "target" in new and "pos" in cam and "target" in cam:
                    d_old = float(np.linalg.norm(np.subtract(cam["pos"], cam["target"]))); d_new = float(np.linalg.norm(np.subtract(new["pos"], new["target"])))
                    s_now = _sign(math.log(max(d_new, 1e-9) / max(d_old, 1e-9)))
                    s_prev = hist[-1]["detail"].get("dolly_sign", 0)
                    if s_now * s_prev < 0 and len(hist) >= 2:   # dolly direction keeps flipping: take half the step
                        for k in ("pos", "target"):
                            new[k] = [float(0.5 * (a + b)) for a, b in zip(cam[k], new[k])]
                        if "ortho_height" in new and "ortho_height" in cam:
                            new["ortho_height"] = 0.5 * (float(new["ortho_height"]) + float(cam["ortho_height"]))
                    dolly = s_now
                else:
                    d_old = float(np.linalg.norm(np.subtract(cam.get("pos", [0, -3, 1]), cam.get("target", [0, 0, 0]))))
                    d_new = float(np.linalg.norm(np.subtract(new.get("pos", cam.get("pos", [0, -3, 1])), new.get("target", cam.get("target", [0, 0, 0])))))
                    dolly = _sign(math.log(max(d_new, 1e-9) / max(d_old, 1e-9)))
                for k in fix.get("remove", []) or []:
                    cam.pop(k, None)
                cam.update(new)
                det = {"camera": {k: new[k] for k in new}, "dolly_sign": dolly}
                rr_ = fix.get("rotate_rig")
                if rr_ and abs(float(rr_.get("degrees", 0))) > 1:
                    _rotate_rig(sc, rr_.get("pivot", [0, 0, 0]), float(rr_["degrees"])); det["rotate_rig_deg"] = float(rr_["degrees"])
                record(act, code, det, "full")
            elif act == "set_focus":
                pending_focus = (fix, code)
            elif act == "scale_light":
                l = _find_light(sc, fix.get("light"))
                if l is None:
                    record(act, code, {"light": fix.get("light")}, "none", "light not found"); continue
                f = float(fix.get("factor", 1)) ** (0.5 ** len(hist))
                for k in ("power", "irradiance"):
                    if k in l:
                        l[k] = float(l[k]) * f
                record(act, code, {"light": fix.get("light"), "factor": round(f, 4)}, "full")
            elif act == "separate":
                k = 0.5 ** len(hist); det = {}
                s = fix.get("scale_light")
                if s:
                    l = _find_light(sc, s.get("light"))
                    if l is not None:
                        f = float(s.get("factor", 1)) ** k
                        for kk in ("power", "irradiance"):
                            if kk in l:
                                l[kk] = float(l[kk]) * f
                        det["scale_light"] = {"light": s.get("light"), "factor": round(f, 4)}
                a = fix.get("add_light")
                if a and _find_light(sc, a.get("name")) is None:
                    sc.setdefault("lights", []).append(copy.deepcopy(a)); det["add_light"] = a.get("name")
                m = fix.get("scale_material")
                if m:
                    f = float(m.get("factor", 1)) ** k
                    for mat in sc.setdefault("materials", []):
                        if mat.get("name") == m.get("material"):
                            base = mat.get("base", [0.8, 0.8, 0.8])
                            mat["base"] = _scale_colour(base, f, 0.004, 0.9)
                            det["scale_material"] = {"material": m.get("material"), "factor": round(f, 4), "base": mat["base"]}
                            break
                    else:
                        v = round(float(min(0.9, max(0.004, 0.8 * f))), 5)
                        sc["materials"].append({"name": m.get("material"), "base": [v, v, v], "roughness": 0.6})
                        det["scale_material"] = {"material": m.get("material"), "factor": round(f, 4), "base": [v, v, v], "created": True}
                b = fix.get("scale_background")
                if b:
                    f = float(b.get("factor", 1)) ** k
                    env = sc.setdefault("env", {}); bg = env.setdefault("background", {})
                    if bg.get("mode") in (None, "env"):
                        col = env.get("color") or env.get("bottom") or [0.3, 0.3, 0.3]
                        bg.update(mode="color", color=list(col))
                    for kk in ("color", "top", "bottom"):
                        if kk in bg:
                            bg[kk] = _scale_colour(bg[kk], f, 0.002, 1.0)
                    det["scale_background"] = {"factor": round(f, 4)}
                if det:
                    record(act, code, det, "full")
                else:
                    record(act, code, {}, "none", "nothing applicable")
            elif act == "add_light":
                a = fix.get("light") or {}
                if a and _find_light(sc, a.get("name")) is None:
                    sc.setdefault("lights", []).append(copy.deepcopy(a)); record(act, code, {"light": a.get("name"), "power": a.get("power")}, "full")
                else:
                    record(act, code, {}, "none", "light already present")
            elif act == "increase_samples":
                r = sc.setdefault("render", {}); det = {}
                if "spp" in fix:
                    r["spp"] = int(max(int(r.get("spp", 16) or 16), int(fix["spp"]))); det["spp"] = r["spp"]
                if "adaptive" in fix and r.get("adaptive"):
                    r["adaptive"] = float(min(float(r["adaptive"]), float(fix["adaptive"]))); det["adaptive"] = r["adaptive"]
                if "clamp" in fix:
                    r["clamp"] = float(fix["clamp"]); det["clamp"] = r["clamp"]
                record(act, code, det, "full")
            elif act == "set_render":
                r = sc.setdefault("render", {}); det = {}
                for k in ("transmission_depth", "max_depth"):
                    if k in fix:
                        r[k] = int(max(int(r.get(k, 0) or 0), int(fix[k]))); det[k] = r[k]
                record(act, code, det, "full")
            elif act == "snap_to_floor":
                dz = float(fix.get("dz", 0)) * (0.5 if len(hist) >= 2 else 1.0)
                mi = fix.get("model", -1)
                if mi is not None and mi >= 0 and mi < len(sc.get("models", [])):
                    mo = sc["models"][mi]; t = list(mo.get("transform") or [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
                    t[11] = float(t[11]) + dz; mo["transform"] = t
                else:
                    for pr in sc.get("primitives", []) or []:
                        if pr.get("name", pr.get("type")) == fix.get("primitive"):
                            p = list(pr.get("pos", [0, 0, 0])); p[2] = float(p[2]) + dz; pr["pos"] = p
                if fix.get("follow_camera"):
                    pending_dz += dz
                record(act, code, {"model": mi, "dz": round(dz, 6)}, "full")
            else:
                record(act or "unknown", code, {}, "none", "unknown action")
        except Exception as e:  # a malformed fix must never break the caller's loop
            record(act or "unknown", code, {"error": str(e)}, "none", "failed: %s" % e)

    if pending_dz:   # the subject was moved vertically: camera (old or newly computed) and lights follow it
        cam = sc.get("camera", {})
        for k in ("pos", "target", "focus_point"):
            if k in cam:
                v = list(cam[k]); v[2] = float(v[2]) + pending_dz; cam[k] = v
        for l in sc.get("lights", []) or []:
            for k in ("pos", "target"):
                if k in l:
                    v = list(l[k]); v[2] = float(v[2]) + pending_dz; l[k] = v
        old_cam = copy.deepcopy(old_cam)
        for k in ("pos", "target"):
            if k in old_cam:
                v = list(old_cam[k]); v[2] = float(v[2]) + pending_dz; old_cam[k] = v
    if pending_focus is not None:
        fix, code = pending_focus
        cam = sc.setdefault("camera", {})
        fd = float(fix.get("focus_dist", 0))
        if "set_camera" in done and W and H and fd > 0:
            a = ims.Camera(old_cam, W, H); b = ims.Camera(cam, W, H)   # keep the focus on the same world point after the move
            fd2 = float((a.pos + a.fwd * fd - b.pos) @ b.fwd)
            fd = fd2 if fd2 > 1e-4 else b.dist
        if fd > 0:
            cam.pop("focus_point", None); cam["focus_dist"] = round(fd, 6)
        det = {"focus_dist": cam.get("focus_dist")}
        if "aperture" in fix and "aperture" in cam and not cam.get("fstop"):
            cam["aperture"] = float(fix["aperture"]); det["aperture"] = cam["aperture"]
        elif fix.get("fstop"):
            cam["fstop"] = float(fix["fstop"]); cam.pop("aperture", None); det["fstop"] = cam["fstop"]
        record("set_focus", code, det, "full")

    sc["_autofix_log"] = log
    return sc, rerender
