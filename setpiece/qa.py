"""Setpiece render QA: the eyes of an LLM caller. Inspects a finished render numerically and reports problems.

    report = setpiece.qa.analyze(resolved_scene, prefix, stats=None, intent=None)
    text   = setpiece.qa.describe(report)                  # <= 12 lines for an LLM
    python3 -m setpiece.qa scene.core.json [--intent '{"view": "front"}'] [--describe] [--fix fixed.core.json]

Inputs: the RESOLVED core scene (docs/CORE_SCENE_FORMAT.md), the AOVs at `<prefix>.<aov>.npy`, the final PNG at
`scene["output"]["image"]` (tone mapping matters for clipping) and the stats JSON (`object_names`).
Every issue code, metric and threshold is documented in docs/QA.md. Fixes are applied by `setpiece.autofix.apply`.
"""
import json, math, os, re, sys, time
import numpy as np
import cv2
from . import imgstats as ims
from .imgstats import Camera, pct

# ------------------------------------------------------------------------------------------------------ thresholds
T = {
    # exposure (display values are sRGB-encoded 0..1)
    "clip_level": 0.98, "crush_level": 0.03,
    "key_target": {"neutral": 0.46, "high_key": 0.58, "low_key": 0.32},
    "key_warn": 0.14, "key_error": 0.24,
    "blown_diffuse_error": 0.03, "blown_diffuse_warn": 0.008, "spec_ratio": 4.0,
    "bg_clip_warn": 0.2, "bg_clip_error": 0.35, "crushed_warn": 0.45, "crushed_error": 0.7, "range_flat": 0.22,
    # framing
    "fill_default": 0.75, "fill_small_warn": 0.60, "fill_small_error": 0.36, "fill_tight": 0.965, "centre_warn": 0.2,
    "edge_touch_frac": 0.01,
    # view
    "az_tol": 30.0, "el_tol": 20.0, "below_el": -5.0, "tilt_warn": 2.0, "occluded_frac": 0.15,
    # focus
    "coc_px_min": 1.5, "coc_px_rel": 1 / 500.0, "sharp_frac_error": 0.5, "sharp_frac_warn": 0.8, "edge_blur_warn": 4.5, "fstop_max": 32.0,
    # separation
    "sep_contrast": 0.07, "sep_weak_error": 0.6, "sep_weak_warn": 0.4, "sep_dark_both": 0.15,
    # visibility
    "must_see_px_rel": 0.0003, "must_see_px_min": 24, "must_see_lum": 0.06, "detail_contrast": 0.022,
    # lighting
    "flat_directionality": 0.45, "flat_part_ratio": 2.0, "flat_shadow_depth": 0.24, "harsh_black_frac": 0.35, "cast_warn": 0.3, "spec_metal_ratio": 2.5,
    # noise
    "noise_warn": 0.045, "noise_error": 0.085, "noise_raw_warn": 0.07, "noise_raw_error": 0.11, "firefly_ratio": 12.0, "firefly_frac": 1e-4,
    # geometry (fractions of the subject bbox diagonal)
    "float_warn": 0.02, "float_error": 0.08, "sunk_warn": 0.03, "sunk_error": 0.12, "scale_outlier": 0.01,
    # glass
    "glass_black_frac": 0.5, "glass_surround": 0.15,
}
MACRO_RE = re.compile(r"macro|detail|close|crop|extreme", re.I)
RIM_RE = re.compile(r"rim|back|hair|kick|edge|separation", re.I)


class _Issues(list):
    def add(self, code, severity, message, fix=None, hint=""):
        self.append({"code": code, "severity": severity, "message": message, "fix": fix, "hint": hint})


def _f(x, nd=4):
    try:
        x = float(x)
    except Exception:
        return 0.0
    return round(x, nd) if math.isfinite(x) else 0.0


def _v(a):
    return [round(float(x), 6) for x in a]


def analyze(resolved_scene, prefix, stats=None, intent=None):
    """Inspect a finished render. See the module docstring and docs/QA.md. Never raises: an internal failure is
    reported as issue QA_INTERNAL_ERROR (severity error, because the image could not be verified)."""
    try:
        return _analyze(resolved_scene, prefix, stats, intent)
    except Exception as e:
        import traceback
        iss = _Issues()
        iss.add("QA_INTERNAL_ERROR", "error", "QA could not analyse this render: %s: %s (%s)" % (type(e).__name__, e, traceback.format_exc().strip().splitlines()[-2].strip()[:160]),
                None, "check that the AOV files match the scene (same width/height, same render) and report this message")
        return _finish(iss, {}, {}, time.time())


def _analyze(resolved_scene, prefix, stats=None, intent=None):
    t0 = time.time()
    scene = resolved_scene or {}
    intent = dict(intent or {})
    issues = _Issues(); M = {}; objects = {}
    out = scene.get("output", {}) or {}
    aov = ims.load_aovs(prefix)
    if "beauty" not in aov:
        issues.add("RENDER_MISSING", "error", "no beauty AOV at %s.beauty.npy: the render did not run or output.prefix is not set" % prefix,
                   None, "set scene['output']['prefix'] and run `setpiece_core render`")
        return _finish(issues, M, objects, t0)
    Hf, Wf = aov["beauty"].shape[:2]
    npx = Hf * Wf
    S = max(1, int(math.ceil(math.sqrt(npx / 350000.0))))   # statistics run on every S-th pixel; bbox/counts/noise use full res
    objid_full = aov["objid"] if "objid" in aov else np.full((Hf, Wf), -1, np.int32)
    full = aov
    aov = {k: np.ascontiguousarray(v[::S, ::S]) for k, v in aov.items()}
    beauty = aov["beauty"].astype(np.float32, copy=False)
    H, W = beauty.shape[:2]
    M["stride"] = S
    bad = ~np.isfinite(beauty)
    M["nan_pixels"] = int(bad.any(2).sum())
    if M["nan_pixels"]:
        issues.add("RENDER_NAN", "error", "%d sampled pixels (%.2f%%) are NaN/Inf in the beauty AOV" % (M["nan_pixels"], 100.0 * M["nan_pixels"] / (H * W)),
                   {"action": "increase_samples", "clamp": 8.0, "rerender": "full"},
                   "look for zero-size lights, zero-scale transforms or degenerate materials (ior 0, roughness < 0)")
        beauty = np.nan_to_num(beauty, nan=0.0, posinf=0.0, neginf=0.0)
    L = np.maximum(ims.lum(beauty), 0)
    objid = aov.get("objid"); objid = objid.astype(np.int32) if objid is not None else np.full((H, W), -1, np.int32)
    depth = aov.get("depth", np.zeros((H, W), np.float32))
    albedo = aov.get("albedo", np.full((H, W, 3), 0.5, np.float32))
    normal = aov.get("normal", np.zeros((H, W, 3), np.float32))
    alb_l = ims.lum(albedo)
    if stats is None:
        for p in (out.get("stats"), (out.get("image") or "") + ".stats.json", prefix + ".stats.json", prefix + ".png.stats.json"):
            if p and os.path.exists(p):
                try:
                    stats = json.load(open(p)); break
                except Exception:
                    pass
    nodes = ims.scene_nodes(scene)
    names = list((stats or {}).get("object_names") or [n["name"] for n in nodes])
    nobj = max(len(names), int(objid_full.max()) + 1)
    names += ["object_%d" % i for i in range(len(names), nobj)]
    pool = {}
    for n in nodes:
        pool.setdefault(n["name"], []).append(n)
    node_of = [pool[nm].pop(0) if pool.get(nm) else None for nm in names]
    is_stage = [(nd["stage"] if nd is not None else bool(ims.STAGE_RE.match(nm))) for nm, nd in zip(names, node_of)]
    if not stats and not nodes:   # nothing known about the objects: whatever touches all four frame borders is the stage
        b4 = [set(np.unique(objid_full[0, :])), set(np.unique(objid_full[-1, :])), set(np.unique(objid_full[:, 0])), set(np.unique(objid_full[:, -1]))]
        for i in set.intersection(*b4):
            if 0 <= i < nobj:
                is_stage[i] = True
    sub_re = [re.compile(r) for r in _aslist(intent.get("subject_nodes"))]
    if sub_re:
        subj_ids = [i for i, nm in enumerate(names) if any(r.search(nm) for r in sub_re)]
    else:
        subj_ids = [i for i in range(nobj) if not is_stage[i]]
    lut = np.zeros(nobj + 2, bool); lut[np.array(subj_ids, int) + 1] = True
    oid1 = objid + 1
    subj = lut[oid1] if subj_ids else np.zeros((H, W), bool)
    subj_full = (lut[objid_full + 1] if subj_ids else np.zeros((Hf, Wf), bool)) if S > 1 else subj
    hit = objid >= 0
    counts = np.bincount((objid_full + 1).ravel(), minlength=nobj + 1)[1:]
    nsub = int(sum(counts[i] for i in subj_ids))
    cam = Camera(scene.get("camera", {}), Wf, Hf)
    cam_json = dict(scene.get("camera", {}))
    shot = str(intent.get("shot", "") or "")
    macro = bool(MACRO_RE.search(shot)) or bool(intent.get("macro"))
    mood = intent.get("mood", "neutral") if intent.get("mood") in T["key_target"] else "neutral"
    post = scene.get("post", {}) or {}
    rs = scene.get("render", {}) or {}

    # ---- display-referred image + measured tone curve -------------------------------------------------------
    png_full, _ = ims.load_png(out.get("image"), raw=True)
    if png_full is not None and png_full.shape[:2] != (Hf, Wf):
        png_full = None
    png = ims.to_float_rgb(png_full[::S, ::S]) if png_full is not None else None
    if png is not None:
        Yd = ims.lum(png); Dmax = png.max(2)
        curve = ims.ToneCurve(L, Yd, post.get("tonemap", "filmic"))
    else:
        curve = ims.ToneCurve(None, None, post.get("tonemap", "filmic"), 2.0 ** float(post.get("exposure", 0) or 0))
        Yd = curve.fwd(L).astype(np.float32); Dmax = curve.fwd(beauty.max(2)).astype(np.float32)
    M["display_from_png"] = int(png is not None)
    M["width"], M["height"] = Wf, Hf

    # ---- per-object table ------------------------------------------------------------------------------------
    cnt_s = np.maximum(np.bincount(oid1.ravel(), minlength=nobj + 1)[1:], 1)
    lsum = np.bincount(oid1.ravel(), weights=Yd.ravel(), minlength=nobj + 1)[1:] / cnt_s * counts   # mean display luminance * pixels
    boxes = ims.per_object_bboxes(objid, nobj, S, Wf, Hf)
    hull = {}
    for i, nm in enumerate(names):
        nd = node_of[i]; vf = 1.0 if counts[i] else 0.0
        if nd is not None and not is_stage[i]:
            px, z = cam.project(nd["corners"])
            if np.all(z > 1e-6):
                a = ims.hull_area_in_frame(px, Wf, Hf); hull[i] = a
                vf = min(1.0, counts[i] / a) if a >= 1 else 0.0
        key = nm if nm not in objects else "%s@%d" % (nm, i)
        objects[key] = {"pixels": int(counts[i]), "visible_fraction": _f(vf, 3), "mean_luminance": _f(lsum[i] / counts[i], 4) if counts[i] else 0.0,
                        "bbox_px": boxes.get(i), "stage": bool(is_stage[i]), "subject": i in subj_ids}

    # ---- full-resolution crop (<= 720x560 around the subject) for noise / sharpness measurements ----------------
    if S > 1:
        cw, ch = min(Wf, 720), min(Hf, 560)
        bbq = ims.bbox_of(subj_full, 2) if nsub else None
        ccx, ccy = ((bbq[0] + bbq[2]) // 2, (bbq[1] + bbq[3]) // 2) if bbq else (Wf // 2, Hf // 2)
        x0 = int(min(max(ccx - cw // 2, 0), Wf - cw)); y0 = int(min(max(ccy - ch // 2, 0), Hf - ch))
        sl = (slice(y0, y0 + ch), slice(x0, x0 + cw))
        cb = np.nan_to_num(np.asarray(full["beauty"][sl], np.float32)); cL = np.maximum(ims.lum(cb), 0)
        crop = {"objid": np.asarray(objid_full[sl]), "subj": np.asarray(subj_full[sl]), "L": np.ascontiguousarray(cL),
                "alb_l": ims.lum(full["albedo"][sl]) if "albedo" in full else np.full((ch, cw), 0.5, np.float32),
                "normal": np.asarray(full["normal"][sl], np.float32) if "normal" in full else np.zeros((ch, cw, 3), np.float32),
                "Yd": np.ascontiguousarray(ims.lum(ims.to_float_rgb(png_full[sl])) if png_full is not None else curve.fwd(cL).astype(np.float32))}
    else:
        crop = {"objid": objid, "subj": subj, "L": np.ascontiguousarray(L), "alb_l": alb_l, "normal": normal, "Yd": np.ascontiguousarray(Yd.astype(np.float32))}

    # ---- subject geometry ------------------------------------------------------------------------------------
    snodes = [node_of[i] for i in subj_ids if node_of[i] is not None]
    if snodes:
        pts = np.concatenate([n["corners"] for n in snodes]); slo, shi = pts.min(0), pts.max(0)
    elif nsub and subj.any():
        bb = [v * S for v in ims.bbox_of(subj, 1)]; zs = depth[subj]; zn, zf = pct(zs, 2), pct(zs, 98)
        pts = np.array([cam.unproject(x, y, z) for x in (bb[0], bb[2] + 1) for y in (bb[1], bb[3] + 1) for z in (zn, zf)]); slo, shi = pts.min(0), pts.max(0)
    else:
        pts = None; slo = shi = cam.target
    centre = (np.asarray(slo) + np.asarray(shi)) / 2
    diag = float(np.linalg.norm(np.asarray(shi) - np.asarray(slo))) or cam.dist * 0.2 or 1.0
    M["subject_pixels"] = nsub; M["subject_area_frac"] = _f(nsub / npx)
    M["subject_diag_m"] = _f(diag, 5)
    floor_z = None
    fl = [n["floor_z"] for n in nodes if n.get("floor_z") is not None and n["floor_z"] <= centre[2] + 1e-9]
    if fl:
        floor_z = max(fl)

    fill_t = float(intent.get("fill", T["fill_default"]) or T["fill_default"])
    fill_t = min(max(fill_t, 0.1), 0.95)
    plan = {"orbit": None, "level": False, "fit": False, "reframe": False}   # one camera fix shared by all view/framing issues
    cam_issue_idx = []

    def cam_issue(code, sev, msg, hint):
        cam_issue_idx.append(len(issues)); issues.add(code, sev, msg, None, hint)

    # ============================================================ VIEW
    az, el = cam.view_angles(centre)
    M["view_azimuth"], M["view_elevation"] = _f(az, 2), _f(el, 2)
    M["camera_distance_m"] = _f(np.linalg.norm(cam.pos - centre), 5)
    roll = cam.roll_deg(); M["horizon_tilt_deg"] = _f(roll, 2)
    iv = ims.parse_view(intent.get("view"))
    if intent.get("view") is not None and iv is None:
        issues.add("INTENT_UNKNOWN_VIEW", "info", "intent view %r is not a known view name; use one of %s or {azimuth, elevation}" % (intent.get("view"), sorted(ims.VIEWS)), None, "")
    if iv:
        daz = ims.ang_diff(az, iv[0]); del_ = el - iv[1]
        if iv[2] == "profile":
            daz = min(abs(ims.ang_diff(az, 90)), abs(ims.ang_diff(az, -90)))
        if abs(iv[1]) > 75 or abs(el) > 80 and abs(del_) <= T["el_tol"]:
            daz = 0.0
        M["view_azimuth_error"], M["view_elevation_error"] = _f(daz, 2), _f(del_, 2)
        if abs(daz) > T["az_tol"] or abs(del_) > T["el_tol"]:
            plan["orbit"] = (iv[0] if iv[2] != "profile" else (90.0 if az >= 0 else -90.0), iv[1])
            cam_issue("VIEW_WRONG_SIDE", "error",
                      "camera is at azimuth %.0f deg / elevation %.0f deg around the subject but the intended view '%s' is azimuth %.0f / elevation %.0f (error %.0f / %.0f deg)"
                      % (az, el, iv[2], iv[0], iv[1], daz, del_),
                      "move camera.pos to the intended side: 0 deg azimuth = camera at -Y of the subject, +90 = +X, 180 = +Y")
    want_low = (iv is not None and iv[1] < 0) or bool(re.search(r"low|below|under|worm|bottom", shot, re.I))
    below_floor = floor_z is not None and cam.pos[2] < floor_z - 1e-6
    M["camera_below_floor"] = int(below_floor)
    if below_floor:
        if plan["orbit"] is None:
            plan["orbit"] = (az, iv[1] if iv else 12.0)
        cam_issue("VIEW_CAMERA_BELOW_FLOOR", "error", "camera z=%.4f m is below the floor/backdrop at z=%.4f m: it looks at the underside of the stage" % (cam.pos[2], floor_z),
                  "raise camera.pos[2] above the floor (elevation >= 5 deg)")
    elif el < T["below_el"] and not want_low:
        if plan["orbit"] is None:
            plan["orbit"] = (az, 12.0)
        cam_issue("VIEW_FROM_BELOW", "warn", "camera looks up at the subject from elevation %.0f deg (below it); pass intent view/shot 'low...' if intended" % el,
                  "raise the camera above the subject centre")
    if abs(roll) > 90:
        plan["level"] = True
        cam_issue("VIEW_UPSIDE_DOWN", "error", "camera is upside down (world +Z points down in the image, roll %.0f deg)" % roll, "set camera.up to [0,0,1] and roll to 0")
    elif abs(roll) > T["tilt_warn"] and not re.search(r"dutch|tilt", shot, re.I):
        plan["level"] = True
        cam_issue("VIEW_TILTED", "warn", "horizon is tilted by %.1f deg" % roll, "set camera.roll to 0 and camera.up to [0,0,1]")
    hz = depth[hit]
    near_frac = float((hz < 0.04 * max(np.linalg.norm(cam.pos - centre), 1e-6)).mean()) if hz.size else 0.0
    inside = [n["name"] for n in snodes if np.all(cam.pos > n["lo"]) and np.all(cam.pos < n["hi"]) and n["triangles"] > 0]
    M["near_hit_frac"] = _f(near_frac)
    inside_all = bool(snodes) and bool(np.all(cam.pos > np.asarray(slo)) and np.all(cam.pos < np.asarray(shi)))
    M["camera_inside_subject_bbox"] = int(inside_all)
    if (near_frac > 0.3 or inside_all or (inside and near_frac > 0.05)) and not macro:
        plan["fit"] = True
        cam_issue("VIEW_CAMERA_INSIDE", "error", "camera is inside the subject%s (%.0f%% of pixels hit within 4%% of the subject distance%s)"
                  % ("'s bounding box" if inside_all else " or touching geometry", 100 * near_frac, "; inside the box of part " + ", ".join(inside[:3]) if inside else ""),
                  "pull the camera back outside the subject bounding box; pass intent shot 'macro'/'detail' for an intended interior or extreme close-up")

    # ============================================================ EMPTY / OCCLUDED
    exp_area = 0.0; in_front = False
    if pts is not None and snodes:
        ppx, pz = cam.project(pts); in_front = bool(np.all(pz > 1e-6))
        exp_area = ims.hull_area_in_frame(ppx, Wf, Hf) if in_front else 0.0
    M["subject_expected_px"] = _f(exp_area, 0)
    empty = nsub < max(8, 2e-5 * npx)
    if empty:
        blockers = []
        if exp_area > 0.002 * npx:
            m = np.zeros((H, W), np.uint8)
            hullp = cv2.convexHull(np.clip(ppx / S, -4 * W, 4 * W).astype(np.float32).reshape(-1, 1, 2)).astype(np.int32)
            cv2.fillConvexPoly(m, hullp, 1)
            ids, cnt = np.unique(objid[m > 0], return_counts=True)
            blockers = [names[i] for i in ids[np.argsort(-cnt)] if i >= 0][:3]
        behind_glass = bool(blockers) and not below_floor and all(
            (node_of[names.index(b_)] is not None and node_of[names.index(b_)]["transmission"] > 0.5) for b_ in blockers[:1])
        if behind_glass:
            # a display case, a window, a bell jar: the first surface the camera sees is glass, so the object-id pass
            # holds the glass and the subject cannot be measured. That is a limit of this check, not a wrong picture.
            issues.add("VIEW_BEHIND_GLASS", "warn", "the subject is seen through glass (%s): QA measures the first surface, so framing, exposure and focus of the subject were NOT checked" % blockers[0],
                       None, "look at the image; to have QA measure the subject, render once with that glass hidden (\"hide\": [\"%s\"])" % blockers[0])
        plan["fit"] = True
        if behind_glass:
            pass
        elif below_floor or blockers:
            msg = "no subject pixels: the subject is inside the frame but hidden behind %s" % (", ".join(blockers) or "the stage")
        elif not snodes:
            msg = "no subject pixels: the scene has no subject objects (only stage/backdrop) or every node is hidden"
        else:
            msg = "no subject pixels: the camera does not look at the subject (subject centre %s, camera target %s)" % (_v(centre), _v(cam.target))
        if not behind_glass:
            cam_issue("RENDER_EMPTY", "error", msg, "aim camera.target at the subject centre and place camera.pos outside it, above the floor")
    elif exp_area > 0.005 * npx and nsub < T["occluded_frac"] * exp_area and not macro:
        cam_issue("VIEW_SUBJECT_OCCLUDED", "error", "only %d subject pixels are visible where about %d were expected: the subject is mostly hidden behind other geometry" % (nsub, exp_area),
                  "move the camera so the stage/backdrop is not between camera and subject")
        plan["fit"] = True
        if plan["orbit"] is None and el < 5:
            plan["orbit"] = (az, 12.0)

    # ============================================================ FRAMING
    bb = ims.bbox_of(subj_full, 2) if nsub else None
    cut = False
    Ws, Hs = W, H
    if bb:
        W, H = Wf, Hf   # framing is measured at full resolution
        bw, bh = bb[2] - bb[0] + 1, bb[3] - bb[1] + 1
        fill = max(bw / W, bh / H)
        cx, cy = (bb[0] + bb[2] + 1) / 2.0, (bb[1] + bb[3] + 1) / 2.0
        offx, offy = cx / W - 0.5, cy / H - 0.5
        margins = [bb[0] / W, bb[1] / H, (W - 1 - bb[2]) / W, (H - 1 - bb[3]) / H]
        edge_px = [int(subj_full[:, 0].sum()), int(subj_full[0, :].sum()), int(subj_full[:, -1].sum()), int(subj_full[-1, :].sum())]
        touch = [e >= max(3, T["edge_touch_frac"] * s) for e, s in zip(edge_px, (H, W, H, W))]
        cut = any(touch)
        M.update(fill=_f(fill), fill_w=_f(bw / W), fill_h=_f(bh / H), fill_target=_f(fill_t), centre_offset_x=_f(offx), centre_offset_y=_f(offy),
                 margin_min=_f(min(margins)), edge_touch_px=int(sum(edge_px)), cut_off=int(cut))
        if cut and not macro:
            sides = [s for s, t in zip(("left", "top", "right", "bottom"), touch) if t]
            plan["fit"] = True
            cam_issue("FRAMING_CUT_OFF", "error", "subject is cut off at the %s frame edge(s) (%d subject pixels on the border, fill %.2f)" % ("/".join(sides), sum(edge_px), fill),
                      "dolly the camera back or reduce zoom; pass intent shot 'macro'/'detail' if a crop is intended")
        elif fill < T["fill_small_warn"] * fill_t:
            sev = "error" if fill < T["fill_small_error"] * fill_t else "warn"
            plan["reframe"] = True
            cam_issue("FRAMING_TOO_SMALL", sev, "subject fills only %.0f%% of the frame (target %.0f%%): bbox %dx%d px in %dx%d" % (100 * fill, 100 * fill_t, bw, bh, W, H),
                      "dolly in by a factor %.2f or narrow the fov" % (fill_t / fill))
        elif fill > max(T["fill_tight"], fill_t + 0.15) and not macro:
            plan["reframe"] = True
            cam_issue("FRAMING_TOO_TIGHT", "warn", "subject fills %.0f%% of the frame (target %.0f%%), no breathing room (min margin %.1f%%)" % (100 * fill, 100 * fill_t, 100 * min(margins)),
                      "dolly out slightly")
        elif fill > fill_t / T["fill_small_warn"] and intent.get("fill") is not None and not macro:
            plan["reframe"] = True
            cam_issue("FRAMING_TOO_TIGHT", "warn", "subject fills %.0f%% of the frame but intent asks for %.0f%%" % (100 * fill, 100 * fill_t), "dolly out")
        if not cut and max(abs(offx), abs(offy)) > T["centre_warn"] and not macro:
            plan["reframe"] = True
            cam_issue("FRAMING_OFF_CENTRE", "warn", "subject bbox centre is offset by %.0f%% of width / %.0f%% of height from the frame centre" % (100 * offx, 100 * offy),
                      "pan the camera (move pos and target together) toward the subject")
    W, H = Ws, Hs

    # ============================================================ VISIBILITY (may request an orbit)
    # a scout render (scene.py `_scout`) is smaller than the image it stands in for: `qa_scale` = full height / this height,
    # so pixel thresholds are evaluated as if the frame had its final size
    ks = max(1.0, float(intent.get("qa_scale", 1.0) or 1.0))
    need_px = max(T["must_see_px_min"] / (ks * ks), T["must_see_px_rel"] * npx)
    M["must_see_min_pixels"] = int(need_px)
    ms_ids = []
    for rx in _aslist(intent.get("must_see")):
        try:
            r = re.compile(rx)
        except re.error:
            issues.add("INTENT_BAD_REGEX", "info", "must_see pattern %r is not a valid regex" % rx, None, ""); continue
        ids = [i for i, nm in enumerate(names) if r.search(nm)]
        if not ids:
            issues.add("VISIBILITY_NO_SUCH_NODE", "warn", "must_see pattern %r matches no object; known objects: %s" % (rx, ", ".join(names[:30])), None, "check the node name (see `setpiece_core info model.glb`)")
            continue
        ms_ids += ids
        tot = int(sum(counts[i] for i in ids))
        if tot < need_px:
            nd = next((node_of[i] for i in ids if node_of[i] is not None), None)
            hint = "orbit the camera toward the part, hide or move the occluding parts, or use a section/exploded view"
            if nd is not None and plan["orbit"] is None and not empty:
                off = (nd["lo"] + nd["hi"]) / 2 - centre
                ext = nd["hi"] - nd["lo"]; ax = int(np.argmin(ext))
                if ext[ax] < 0.4 * float(np.median(ext)) and abs(off[ax]) > 0.01 * diag:
                    dv = np.zeros(3); dv[ax] = 1.0 if off[ax] > 0 else -1.0     # a plate-like part: look at its outward face
                else:
                    dv = off / max(np.linalg.norm(off), 1e-9) if np.linalg.norm(off) > 0.02 * diag else None
                if dv is not None:
                    paz = math.degrees(math.atan2(dv[0], -dv[1])) if np.linalg.norm(dv[:2]) > 0.3 else az
                    pel = 60.0 if dv[2] > 0.8 else max(el, 12.0)
                    plan["orbit"] = (paz, pel if iv is None else max(pel, iv[1]))
                    hint += "; the part faces azimuth %.0f deg of the subject" % paz
            cam_issue("VISIBILITY_MUST_SEE_HIDDEN", "error", "must_see %r has %d visible pixels (need >= %d): %s" % (rx, tot, need_px, ", ".join("%s=%d" % (names[i], counts[i]) for i in ids[:5])), hint)
        else:
            ml = float(sum(lsum[i] for i in ids) / tot)
            if ml < T["must_see_lum"]:
                issues.add("VISIBILITY_MUST_SEE_DARK", "error", "must_see %r is visible (%d px) but in darkness: mean display luminance %.3f < %.2f" % (rx, tot, ml, T["must_see_lum"]),
                           {"action": "exposure_ev", "delta_ev": _f(min(2.0, math.log2(T["must_see_lum"] * 2.5 / max(ml, 0.004))), 3), "rerender": "post"},
                           "add a fill light aimed at the part or lighten its material")
    hidden = [names[i] for i in subj_ids if counts[i] == 0 and hull.get(i, 0) > 0.001 * npx]
    M["subject_objects"] = len(subj_ids); M["subject_objects_hidden"] = len(hidden)
    if hidden and not empty:
        issues.add("VISIBILITY_PART_HIDDEN", "info", "%d subject part(s) are inside the frame but have no visible pixel: %s" % (len(hidden), ", ".join(hidden[:8])), None,
                   "normal for internal/far-side parts; list parts that matter in intent must_see")

    # ---- resolve the single camera fix -------------------------------------------------------------------------
    if cam_issue_idx:
        new_cam = None
        try:
            if (plan["orbit"] or plan["fit"]) and pts is not None:
                d = ims.view_dir(*plan["orbit"]) if plan["orbit"] else None
                if d is None and (empty or below_floor):
                    d = ims.view_dir(az, max(el, 12.0))
                new_cam = ims.fit_camera(cam_json, Wf, Hf, pts, fill_t, d, level=True)
            elif plan["reframe"] and bb is not None:
                new_cam = ims.reframe_measured(cam_json, Wf, Hf, bb, pct(depth[subj], 50), fill_t)
                if plan["level"]:
                    new_cam["up"] = [0, 0, 1]; new_cam.pop("roll", None)
            elif plan["level"]:
                new_cam = dict(cam_json); new_cam["up"] = [0, 0, 1]; new_cam.pop("roll", None)
        except Exception as e:  # never let a fix computation break the report
            issues.add("QA_INTERNAL", "info", "camera fix could not be computed: %s" % e, None, "")
        if new_cam is not None:
            keys = ("pos", "target", "up", "roll", "ortho_height", "focus_dist", "shift")
            fix = {"action": "set_camera", "camera": {k: new_cam[k] for k in keys if k in new_cam}, "remove": [k for k in ("roll", "shift") if k in cam_json and k not in new_cam],
                   "rerender": "full"}
            if plan["orbit"] and abs(el) < 80 and abs(plan["orbit"][1]) < 80 and abs(ims.ang_diff(plan["orbit"][0], az)) > 15:
                fix["rotate_rig"] = {"pivot": _v(centre), "degrees": _f(ims.ang_diff(plan["orbit"][0], az), 2)}   # lights + backdrop follow the camera
            for i in cam_issue_idx:
                issues[i]["fix"] = fix

    # ============================================================ EXPOSURE
    clipm = Dmax >= T["clip_level"]
    M["clip_frac"] = _f(clipm.mean(), 5)
    M["crushed_frac"] = _f((Yd < T["crush_level"]).mean(), 5)
    M["display_p01"], M["display_p50"], M["display_p99"] = _f(pct(Yd, 1)), _f(pct(Yd, 50)), _f(pct(Yd, 99))
    M["dynamic_range_used"] = _f(M["display_p99"] - M["display_p01"])
    yy = Yd[::2, ::2].ravel().astype(np.float64); sd = yy.std()
    if sd > 1e-6:
        zc = (yy - yy.mean()) / sd; sk = float((zc ** 3).mean()); ku = float((zc ** 4).mean())
        M["histogram_bimodality"] = _f((sk * sk + 1) / max(ku, 1e-6))
    else:
        M["histogram_bimodality"] = 0.0
    M["tone_white_linear"] = _f(curve.inv(T["clip_level"]), 5)
    M["linear_over_white_frac"] = _f((L > curve.inv(0.975)).mean(), 5)
    # incident-light estimate ("grey card at the subject"): beauty/albedo on diffuse surfaces in and around the subject bbox
    dl = np.ones(nobj + 2, bool); dl[0] = False
    for i, nd in enumerate(node_of):
        if nd is not None and (nd["metallic"] > 0.3 or nd["transmission"] > 0.3):
            dl[i + 1] = False
    near = np.zeros((H, W), bool)
    if bb:
        ex, ey = 0.35 * (bb[2] - bb[0] + 1) + 8, 0.35 * (bb[3] - bb[1] + 1) + 8
        near[max(0, int((bb[1] - ey) / S)):int((bb[3] + ey) / S) + 1, max(0, int((bb[0] - ex) / S)):int((bb[2] + ex) / S) + 1] = True
    else:
        near[:] = True
    ref_mask = near & dl[oid1] & (alb_l > 0.004)
    M["exposure_ref_diffuse"] = 1
    if int(ref_mask.sum()) < max(64, 0.002 * H * W):
        ref_mask = subj & (alb_l > 0.004) if subj.any() else hit & (alb_l > 0.004); M["exposure_ref_diffuse"] = 0
    if int(ref_mask.sum()) < 16:
        ref_mask = np.ones((H, W), bool)
    illum = float(np.median(L[ref_mask] / np.maximum(alb_l[ref_mask], 0.004)))
    sa = alb_l[subj] if subj.any() else alb_l[ref_mask]
    alb_med = float(np.median(np.maximum(sa, 0.03)))
    x_ref = max(illum * 0.18 ** 0.75 * min(max(alb_med, 0.04), 0.8) ** 0.25, 1e-7)   # grey card, nudged 25% toward the subject's own tone
    slut = np.zeros(nobj + 2, bool); slut[np.array([i for i in range(nobj) if is_stage[i]], int) + 1] = True
    stg = near & slut[oid1]
    if int(stg.sum()) > 200:   # how deep is the darkest shadow the subject casts on the stage next to it
        shd = cv2.blur((L / np.maximum(alb_l, 0.004)).astype(np.float32), (5, 5))[stg]
        M["shadow_depth"] = _f(1 - pct(shd, 3) / max(float(np.median(shd)), 1e-9), 3)
    key = float(curve.fwd(x_ref)); target = T["key_target"][mood]
    M.update(illumination=_f(illum, 5), subject_albedo_median=_f(alb_med), exposure_key=_f(key), exposure_key_target=target,
             post_exposure_ev=_f(post.get("exposure", 0) or 0, 3))
    ev_key = math.log2(curve.inv(target) / x_ref)
    M["exposure_ev_to_target"] = _f(ev_key, 3)
    nsub_s = int(subj.sum())
    if nsub_s:
        ys = Yd[subj]; cs = clipm[subj]
        specm = (L[subj] / np.maximum(alb_l[subj], 0.02)) > T["spec_ratio"] * max(illum, 1e-9)
        # polished metal has no diffuse surface: every clipped pixel on it is the reflection of a light, which is
        # meant to clip. (Counting those as "blown diffuse" darkened gold and chrome subjects by a stop.)
        ml = np.zeros(nobj + 2, bool)
        for i_, nd_ in enumerate(node_of):
            if nd_ is not None and nd_["metallic"] > 0.5 and nd_["roughness"] < 0.4:
                ml[i_ + 1] = True
        specm = specm | ml[oid1][subj]
        blown_diff = float((cs & ~specm).mean()); spec_clip = float((cs & specm).mean())
        crushed_s = float((ys < T["crush_level"]).mean())
        M.update(subject_median=_f(np.median(ys)), subject_mean=_f(ys.mean()), clip_frac_subject=_f(cs.mean(), 5), blown_diffuse_frac_subject=_f(blown_diff, 5),
                 specular_clip_frac_subject=_f(spec_clip, 5), crushed_frac_subject=_f(crushed_s, 5), subject_black_frac=_f((ys < 0.015).mean(), 5))
        bgm = ~subj
        M["clip_frac_background"] = _f(clipm[bgm].mean(), 5) if bgm.any() else 0.0
        M["background_median"] = _f(np.median(Yd[bgm][::3]), 4) if bgm.any() else 0.0
    else:
        blown_diff = float(clipm.mean()); crushed_s = float((Yd < T["crush_level"]).mean())
        M["background_median"] = _f(np.median(Yd[::2, ::2]))
    ev_fix = None; exp_code = None
    over = key - target; sub_med = M.get("subject_median", key)
    if empty:
        exp_code = "SKIPPED"   # no subject in frame: exposure cannot be judged, fix the camera first
    elif blown_diff > T["blown_diffuse_error"] or over > T["key_error"]:
        diffuse_l = L[subj][~specm] if nsub_s else L.ravel()
        ev_clip = math.log2(curve.inv(0.90) / max(pct(diffuse_l, 97), 1e-7)) if diffuse_l.size else 0.0
        ev_fix = min(ev_key, ev_clip, -0.3); exp_code = "EXPOSURE_BLOWN"
        issues.add(exp_code, "error", "over-exposed: %.1f%% of the subject is clipped diffuse surface (not specular), exposure key %.2f vs target %.2f; %.1f%% of the whole frame clipped"
                   % (100 * blown_diff, key, target, 100 * M["clip_frac"]),
                   {"action": "exposure_ev", "delta_ev": _f(ev_fix, 3), "rerender": "post"},
                   "lights are about %.1fx too strong: scale every light power by %.3f or lower post.exposure by %.1f EV" % (2 ** -ev_fix, 2 ** ev_fix, -ev_fix))
    elif blown_diff > T["blown_diffuse_warn"] or over > T["key_warn"]:
        ev_fix = min(ev_key, -0.2); exp_code = "EXPOSURE_HOT"
        issues.add(exp_code, "warn", "slightly over-exposed: exposure key %.2f vs target %.2f, %.1f%% of the subject clipped diffuse" % (key, target, 100 * blown_diff),
                   {"action": "exposure_ev", "delta_ev": _f(ev_fix, 3), "rerender": "post"}, "lower post.exposure by %.1f EV or reduce the key light" % -ev_fix)
    elif over < -T["key_warn"]:
        sev = "error" if over < -T["key_error"] else "warn"
        ev_fix = max(ev_key, 0.2); exp_code = "EXPOSURE_UNDER"
        if nsub_s and (~subj).any():   # do not blow the background while lifting the subject
            ev_fix = max(0.2, min(ev_fix, math.log2(curve.inv(0.93) / max(pct(L[~subj][::3], 90), 1e-7)) if pct(L[~subj][::3], 90) > 0 else ev_fix))
        issues.add(exp_code, sev, "under-exposed: exposure key %.2f vs target %.2f for mood '%s' (subject median display %.2f)" % (key, target, mood, sub_med),
                   {"action": "exposure_ev", "delta_ev": _f(ev_fix, 3), "rerender": "post"},
                   "lights are about %.1fx too weak: scale light power by %.2f or raise post.exposure by %.1f EV" % (2 ** ev_fix, 2 ** ev_fix, ev_fix))
    if exp_code is None and nsub_s and crushed_s > T["crushed_warn"] and mood != "low_key":
        sev = "error" if crushed_s > T["crushed_error"] else "warn"
        lift = min(1.0, max(0.3, math.log2(curve.inv(0.12) / max(float(np.median(L[subj])), 1e-7))))
        issues.add("EXPOSURE_CRUSHED", sev, "%.0f%% of the subject is crushed to black (display < %.2f) although the light level is right: the subject finish is very dark (median albedo %.2f)"
                   % (100 * crushed_s, T["crush_level"], alb_med), {"action": "exposure_ev", "delta_ev": _f(lift, 3), "rerender": "post"},
                   "lighten the material base colour / lower its metallic, or add a large soft light that reflects in it")
    # any clipped channel counts: a brown table pushed to flat yellow has lost its texture just as a white one has
    if nsub and M.get("clip_frac_background", 0) > T["bg_clip_warn"] and mood != "high_key" and intent.get("background") != "light" and exp_code not in ("EXPOSURE_BLOWN", "SKIPPED"):
        issues.add("EXPOSURE_BACKGROUND_BLOWN", "error" if M["clip_frac_background"] > T["bg_clip_error"] else "warn",
                   "%.0f%% of the background is clipped (blown out)" % (100 * M["clip_frac_background"]), None,
                   "darken the backdrop material or flag the lights off it; pass intent background 'light' or mood 'high_key' if intended")
    if M["dynamic_range_used"] < T["range_flat"] and exp_code is None and nsub >= 0.03 * npx and not cam_issue_idx:
        issues.add("EXPOSURE_LOW_CONTRAST", "warn", "image uses only %.0f%% of the display range (p1 %.2f .. p99 %.2f): it will look flat/foggy" % (100 * M["dynamic_range_used"], M["display_p01"], M["display_p99"]),
                   {"action": "contrast", "factor": _f(min(1.6, max(1.1, 0.45 / max(M["dynamic_range_used"], 0.05))), 3), "rerender": "post"}, "raise post.contrast or add a stronger key light")
    bgi = intent.get("background")
    if bgi in ("light", "dark") and nsub:
        bm = M["background_median"]
        if (bgi == "light" and bm < 0.55) or (bgi == "dark" and bm > 0.3):
            issues.add("BACKGROUND_MISMATCH", "warn", "background median display luminance is %.2f but intent asks for a %s background" % (bm, bgi), None,
                       "change the backdrop material base / env.background colour")

    # ============================================================ FOCUS
    coc_thr = max(T["coc_px_min"], T["coc_px_rel"] * Hf * max(1.0, float(intent.get("qa_scale", 1.0) or 1.0))) / max(1.0, float(intent.get("qa_scale", 1.0) or 1.0))
    M["coc_threshold_px"] = _f(coc_thr, 2); M["lens_radius_mm"] = _f(cam.lens_radius * 1000, 3); M["focus_dist_m"] = _f(cam.focus_dist, 5)
    M["fstop_effective"] = _f(cam.focal_mm / (2000 * cam.lens_radius), 2) if cam.lens_radius > 0 else 0.0
    zt = None; fo = intent.get("focus_on")
    if fo is not None:
        if isinstance(fo, (list, tuple)) and len(fo) == 3 and all(isinstance(v, (int, float)) for v in fo):
            zt = float((np.array(fo, np.float64) - cam.pos) @ cam.fwd)
        else:
            try:
                r = re.compile(str(fo)); ids = [i for i, nm in enumerate(names) if r.search(nm) and counts[i] > 0]
                if ids:
                    fl_ = np.zeros(nobj + 2, bool); fl_[np.array(ids) + 1] = True; zt = pct(depth[fl_[oid1]], 50)
            except re.error:
                pass
    if nsub_s:
        zs = depth[subj]; zs = zs[zs > 0]
        if zs.size > 300000:
            zs = zs[:: zs.size // 300000 + 1]
    else:
        zs = np.zeros(0)
    if zs.size:
        zn, zmed, zfar = pct(zs, 2), pct(zs, 50), pct(zs, 98)
        coc = cam.coc_px(zs)
        sharp = float((coc <= coc_thr).mean()); coc_med = float(np.median(coc))
        coc_t = float(cam.coc_px(np.array([zt if zt is not None else zmed]))[0])
        M.update(subject_depth_near=_f(zn, 5), subject_depth_median=_f(zmed, 5), subject_depth_far=_f(zfar, 5), focus_sharp_frac=_f(sharp),
                 coc_median_px=_f(coc_med, 2), coc_target_px=_f(coc_t, 2), coc_max_px=_f(coc.max(), 2))
        # measured sharpness, independent of the lens model and of the objid mask (full-resolution crop): the steepest
        # edge in the albedo / normal AOVs around the subject. width = value range / max gradient: ~2 px when sharp.
        cs_ = crop["subj"]
        reg = cv2.dilate(cs_.astype(np.uint8), np.ones((19, 19), np.uint8)) > 0
        widths = []
        for src in (crop["alb_l"], crop["normal"][:, :, 2], crop["normal"][:, :, 0]):
            v = src[reg]
            rng_ = pct(v, 98) - pct(v, 2) if v.size else 0.0
            if rng_ > 0.05:
                widths.append(rng_ / max(pct(ims.grad_mag(src)[reg], 99.5), 1e-6))
        M["edge_blur_px"] = _f(min(widths), 2) if widths else -1.0
        M["subject_sharpness"] = _f(float(cv2.Laplacian(crop["Yd"], cv2.CV_32F)[cs_].var()) * 1e3, 4) if cs_.any() else 0.0
        if cam.lens_radius > 0 and not cam.ortho:
            z_focus = zt if zt is not None else 2 * zn * zfar / max(zn + zfar, 1e-9)
            z_focus = max(z_focus, 1e-4)
            edge = max(abs(z_focus - zn) / max(zn, 1e-9), abs(zfar - z_focus) / max(zfar, 1e-9))
            r_need = 0.85 * coc_thr * z_focus * cam.tanh / (Hf * edge) if edge > 1e-9 else cam.lens_radius
            n_cur = cam.focal_mm / (2000 * cam.lens_radius); n_need = cam.focal_mm / (2000 * max(r_need, 1e-9))
            want_shallow = macro or bool(re.search(r"bokeh|shallow|portrait", shot, re.I))
            n_new = n_cur if want_shallow else min(max(n_cur, n_need), T["fstop_max"])
            ffix = {"action": "set_focus", "focus_dist": _f(z_focus, 6), "fstop": _f(n_new, 2), "rerender": "full"}
            if "aperture" in cam_json and not cam_json.get("fstop"):
                ffix["aperture"] = _f(cam.focal_mm / (2000 * n_new), 7)
            where = "behind" if cam.focus_dist > zfar else "in front of" if cam.focus_dist < zn else "inside"
            if coc_t > 2 * coc_thr and (sharp < T["sharp_frac_error"] or zt is not None):
                issues.add("FOCUS_MISSED", "error", "out of focus: focus plane at %.3f m is %s the subject (depth %.3f..%.3f m); blur circle on the %s is %.1f px (limit %.1f), only %.0f%% of the subject is sharp"
                           % (cam.focus_dist, where, zn, zfar, "focus_on target" if zt is not None else "subject", coc_t, coc_thr, 100 * sharp)
                           + ("; measured edge width %.1f px (2 = sharp)" % M["edge_blur_px"] if M["edge_blur_px"] > 0 else ""), ffix,
                           "set camera.focus_dist to %.3f m (or focus_point to the detail) and fstop >= %.1f" % (z_focus, n_need))
            elif sharp < T["sharp_frac_warn"] and not want_shallow:
                sev = "error" if sharp < T["sharp_frac_error"] else "warn"
                issues.add("FOCUS_SHALLOW", sev, "depth of field too shallow: only %.0f%% of the subject is within a %.1f px blur circle at f/%.1f (subject depth %.3f..%.3f m, focus %.3f m)"
                           % (100 * sharp, coc_thr, n_cur, zn, zfar, cam.focus_dist), ffix, "stop down to about f/%.0f, or pass intent shot 'macro'/'shallow' if intended" % n_need)
        if M["edge_blur_px"] > T["edge_blur_warn"] and not any(i["code"].startswith("FOCUS_") for i in issues):
            issues.add("FOCUS_BLUR_MEASURED", "warn", "subject is soft: the sharpest edge around it is %.1f px wide (2 = sharp) although the lens model predicts a sharp image: denoiser over-smoothing, a volume/haze in front, or too low resolution" % M["edge_blur_px"],
                       None, "render with more spp and denoise 'none', or raise the resolution")

    # ============================================================ SEPARATION
    if nsub_s and not empty and bb:
        k = max(2, int(round(H / 110.0)))
        ib, ob = ims.bands(subj, k)
        if cut:
            ob[[0, -1], :] = False; ob[:, [0, -1]] = False
        ys_, xs_ = np.nonzero(ib | ob)
        cxm, cym = (bb[0] + bb[2]) / 2.0 / S, (bb[1] + bb[3]) / 2.0 / S
        asp = max((bb[2] - bb[0] + 1) / float(bb[3] - bb[1] + 1), 1e-3)
        sect = ((np.arctan2((ys_ - cym) * asp, xs_ - cxm) + math.pi) / (2 * math.pi) * 8).astype(int) % 8
        inb = ib[ys_, xs_]; yv = Yd[ys_, xs_]
        rgb = png[ys_, xs_] if png is not None else np.repeat(yv[:, None], 3, 1)
        cons = []; weak_names = []
        sn = ["left", "upper-left", "top", "upper-right", "right", "lower-right", "bottom", "lower-left"]
        for s in range(8):
            mi = (sect == s) & inb; mo = (sect == s) & ~inb
            if mi.sum() < 12 or mo.sum() < 12:
                continue
            dy = abs(float(np.median(yv[mi])) - float(np.median(yv[mo])))
            dc = float(np.linalg.norm(np.median(rgb[mi], 0) - np.median(rgb[mo], 0))) * 0.6
            cons.append(max(dy, dc))
            if cons[-1] < T["sep_contrast"]:
                weak_names.append(sn[s])
        if cons:
            weak = len(weak_names) / float(len(cons))
            yi = float(np.median(yv[inb])); yo = float(np.median(yv[~inb]))
            M.update(separation_min=_f(min(cons)), separation_mean=_f(np.mean(cons)), separation_weak_frac=_f(weak), edge_inner_median=_f(yi), edge_outer_median=_f(yo))
            if weak >= T["sep_weak_warn"]:
                sev = "error" if weak >= T["sep_weak_error"] or max(yi, yo) < T["sep_dark_both"] or min(yi, yo) > 0.9 else "warn"
                kind = "dark subject on dark background" if max(yi, yo) < 0.25 else "light subject on light background" if min(yi, yo) > 0.7 else "subject and background have the same tone"
                fix, hint = _separation_fix(scene, nodes, names, objid, ob, yi, yo, curve, L, depth, alb_l, S, cam, centre, diag, az, intent, mood)
                issues.add("SEPARATION_LOW", sev, "%s: silhouette contrast below %.2f on %.0f%% of the outline (%s); edge luminance subject %.2f vs background %.2f"
                           % (kind, T["sep_contrast"], 100 * weak, ", ".join(weak_names), yi, yo), fix, hint)

    # ============================================================ NOISE
    nsmp = aov.get("nsamples"); var = aov.get("variance")
    if nsmp is not None:
        M["spp_mean"] = _f(nsmp.mean(), 2)
    if var is not None:
        M["noise_rel_aov"] = _f(np.median(np.sqrt(np.maximum(var[::2, ::2], 0)) / (L[::2, ::2] + 0.02)), 4)
    Ys = crop["Yd"]; ids_ = crop["objid"]; nrm_c = crop["normal"]
    same = np.ones(ids_.shape, bool)
    same[1:, :] &= ids_[1:, :] == ids_[:-1, :]; same[:-1, :] &= ids_[:-1, :] == ids_[1:, :]
    same[:, 1:] &= ids_[:, 1:] == ids_[:, :-1]; same[:, :-1] &= ids_[:, :-1] == ids_[:, 1:]
    ng = ims.grad_mag(nrm_c[:, :, 0]) + ims.grad_mag(nrm_c[:, :, 1]) + ims.grad_mag(nrm_c[:, :, 2]) + 3 * ims.grad_mag(crop["alb_l"])
    flat = same & (ng < 0.03) & (Ys > 0.04) & (Ys < 0.95)
    if int(flat.sum()) > 400:
        resid = Ys - cv2.medianBlur(Ys, 5)
        sig = 1.4826 * float(np.median(np.abs(resid[flat])))
        M["noise_sigma_display"] = _f(sig, 4); M["flat_region_frac"] = _f(flat.mean(), 3)
    else:
        sig = 0.0; M["noise_sigma_display"] = -1.0
    Lc = crop["L"]; Lm = cv2.medianBlur(Lc, 5)
    white = curve.inv(0.9)
    ff = (Lc > T["firefly_ratio"] * (Lm + 0.02 * white)) & (Lc > white)
    M["firefly_count"] = int(round(int(ff.sum()) * npx / float(Lc.size)))
    spp = int(rs.get("spp", 16) or 16)
    if sig > T["noise_warn"]:
        sev = "error" if sig > T["noise_error"] else "warn"
        mult = float(min(16.0, max(2.0, (sig / (0.6 * T["noise_warn"])) ** 2)))
        new_spp = int(min(1024, max(spp + 4, math.ceil(spp * mult))))
        fix = {"action": "increase_samples", "spp": new_spp, "rerender": "full"}
        if rs.get("adaptive"):
            fix["adaptive"] = _f(max(0.005, float(rs["adaptive"]) / math.sqrt(mult)), 4)
        issues.add("NOISE_HIGH", sev, "noisy: residual grain sigma %.3f (display units) in flat regions at %.1f spp (limit %.3f)" % (sig, M.get("spp_mean", spp), T["noise_warn"]), fix,
                   "raise render.spp to about %d, lower render.adaptive, or enable the denoiser" % new_spp)
    # noise of the RAW beauty AOV seen through the same tone curve: tells when a clean image is clean only thanks to the denoiser
    sig_raw = 0.0
    if int(flat.sum()) > 400:
        Yr = np.ascontiguousarray(curve.fwd(Lc).astype(np.float32))
        sig_raw = 1.4826 * float(np.median(np.abs((Yr - cv2.medianBlur(Yr, 5))[flat])))
    # the beauty AOV may itself be denoised: fall back on the sample statistics (variance-of-the-mean AOV, sample count)
    if M.get("spp_mean", 99) < 2.0:
        sig_raw = max(sig_raw, 0.14)      # measured grain of undenoised renders: 0.14 at 1 spp,
    elif M.get("spp_mean", 99) < 4.0:
        sig_raw = max(sig_raw, 0.08)      # about 0.08 at 3 spp, 0.042 at 8 spp, 0.03 at 16 spp
    M["noise_sigma_raw"] = _f(sig_raw, 4)
    if sig <= T["noise_warn"] and sig_raw > T["noise_raw_warn"]:
        mult = float(min(16.0, max(2.0, (sig_raw / 0.05) ** 2)))
        new_spp = int(min(1024, max(spp + 4, math.ceil(spp * mult))))
        issues.add("NOISE_DENOISED_HEAVY", "error" if sig_raw > T["noise_raw_error"] else "warn",
                   "the image looks clean only because the denoiser smoothed a very noisy render (raw grain sigma %.3f at %.1f spp, limit %.3f): fine detail, small shadows and textures are blotchy or invented"
                   % (sig_raw, M.get("spp_mean", spp), T["noise_raw_warn"]), {"action": "increase_samples", "spp": new_spp, "rerender": "full"},
                   "raise render.spp to about %d" % new_spp)
    if M["firefly_count"] > max(3, T["firefly_frac"] * npx):
        issues.add("NOISE_FIREFLIES", "warn", "%d firefly pixels (isolated, > %.0fx their neighbourhood and above display white)" % (M["firefly_count"], T["firefly_ratio"]),
                   {"action": "increase_samples", "clamp": _f(min(float(rs.get("clamp", 8.0) or 8.0), 4.0), 2), "spp": int(min(1024, spp * 2)), "rerender": "full"},
                   "lower render.clamp (e.g. 4), raise spp, or enlarge tiny bright light sources")

    # ============================================================ DETAIL / LIGHTING
    if nsub_s > 200 and not empty:
        ker = np.ones((5, 5), np.uint8)
        inner = cv2.erode(subj.astype(np.uint8), ker) > 0
        if inner.sum() > 100:
            st = max(1, int(math.sqrt(inner.sum() / 150000.0)))
            ls_y = ims.local_std(Yd, 5); nstd = ims.local_std(normal[:, :, 0], 5) + ims.local_std(normal[:, :, 1], 5) + ims.local_std(normal[:, :, 2], 5)
            astd = ims.local_std(alb_l, 5)
            geo = (nstd + 4 * astd)[inner][::st]; lsy = ls_y[inner][::st]
            thr = max(pct(geo, 85), 0.05)
            dm = geo >= thr
            M["detail_pixels_frac"] = _f(dm.mean())
            # local contrast at detail pixels with the image-noise variance removed (so grain does not count as detail)
            M["detail_contrast"] = _f(math.sqrt(max(float(np.median(lsy[dm])) ** 2 - max(sig, 0.0) ** 2, 0.0))) if dm.sum() > 30 else -1.0
            M["subject_local_contrast"] = _f(np.median(lsy))
            if dm.sum() > 30 and 0 <= M["detail_contrast"] < T["detail_contrast"] and M.get("subject_median", 1) < 0.2 and not any(i["code"].startswith("EXPOSURE_") and i["severity"] == "error" for i in issues):
                lift = 0.7
                if (~subj).any() and pct(L[~subj][::3], 90) > 0:
                    lift = min(lift, math.log2(curve.inv(0.88) / pct(L[~subj][::3], 90)))
                dfix = {"action": "exposure_ev", "delta_ev": _f(lift, 3), "rerender": "post"} if lift >= 0.25 else None
                issues.add("DETAIL_INVISIBLE", "warn", "surface detail (edges, engraving, texture present in the normal/albedo AOVs) has display contrast %.3f < %.3f: it will not read; subject median %.2f"
                           % (M["detail_contrast"], T["detail_contrast"], M["subject_median"]), dfix,
                           "the finish is too dark for its detail: lighten the material base, add a raking light at a low angle across the surface, or raise exposure by ~1 EV")
        # shading vs normals WITHIN each part (removes material differences): directionality of the light and its direction
        st = max(1, nsub_s // 120000)
        ids_s = objid[subj][::st]; nn = normal[subj][::st].astype(np.float64); Lv = L[subj][::st].astype(np.float64)
        if Lv.size > 200:
            yl = np.log(Lv + 1e-3 * float(np.median(Lv)) + 1e-6)
            cn = np.maximum(np.bincount(ids_s, minlength=nobj), 1)
            ym = np.bincount(ids_s, weights=yl, minlength=nobj) / cn
            nm = np.stack([np.bincount(ids_s, weights=nn[:, k_], minlength=nobj) / cn for k_ in range(3)], 1)
            yc = np.clip(yl - ym[ids_s], -2, 2); nc = nn - nm[ids_s]
            coef, *_ = np.linalg.lstsq(nc, yc, rcond=None)
            res = yc - nc @ coef; r2 = 1 - res.var() / max(yc.var(), 1e-12)
            kn = float(np.linalg.norm(coef)); kd = coef / kn if kn > 1e-9 else np.zeros(3)
            ratio = float(np.exp(pct(yc, 90) - pct(yc, 10)))
            M.update(shading_directionality=_f(kn, 3), shading_ratio_p90_p10=_f(min(ratio, 9999), 2), shading_normal_r2=_f(r2, 3), key_dir_x=_f(kd[0], 3), key_dir_y=_f(kd[1], 3), key_dir_z=_f(kd[2], 3),
                     key_elevation_deg=_f(math.degrees(math.asin(max(-1, min(1, kd[2])))), 1),
                     key_azimuth_rel_camera_deg=_f(ims.ang_diff(math.degrees(math.atan2(kd[0], -kd[1])), az), 1))
            if ((kn < T["flat_directionality"] or ratio < T["flat_part_ratio"]) and M.get("shadow_depth", 1.0) < T["flat_shadow_depth"]) or (kn < 0.25 and "shadow_depth" not in M and float(np.abs(nc).mean()) > 0.1):
                R_ = diag / 2; dkey = 3.2 * R_
                kp = centre + ims.view_dir(az - 40.0, 45.0) * dkey
                kfix = {"action": "add_light", "light": {"type": "rect", "name": "qa_key", "pos": _v(kp), "target": _v(centre), "size": [_f(R_ * 2.2, 5), _f(R_ * 2.2, 5)],
                                                         "power": _f(max(1.5 * illum * math.pi ** 2 * dkey * dkey, 1e-6), 5)}, "rerender": "full"}
                issues.add("LIGHT_FLAT", "warn", "lighting is flat: brightness barely depends on surface orientation (directionality %.2f < %.2f) and the subject casts almost no shadow (depth %.2f): it looks pasted on"
                           % (kn, T["flat_directionality"], M.get("shadow_depth", 0)), kfix,
                           "add a key light 30-60 deg off the camera axis and above (key:fill 3:1 or more), lower env.strength")
            elif M.get("subject_black_frac", 0) > T["harsh_black_frac"] and ratio > 30 and alb_med > 0.08 and mood != "low_key":
                fl_l = [l for l in scene.get("lights", []) if re.search(r"fill", str(l.get("name", "")), re.I)]
                fix = {"action": "scale_light", "light": fl_l[0].get("name"), "factor": 2.5, "rerender": "full"} if fl_l else None
                issues.add("LIGHT_HARSH", "warn", "harsh lighting: %.0f%% of the subject is pure black while lit parts are %.0fx brighter" % (100 * M["subject_black_frac"], ratio), fix,
                           "add or strengthen a fill light / environment strength, or use a larger key")
        # colour cast on neutral surfaces
        sat = albedo.max(2) - albedo.min(2)
        neu = hit & (sat < 0.06 * np.maximum(albedo.max(2), 1e-3) + 0.01) & (alb_l > 0.1)
        if int(neu.sum()) > 500:
            mrgb = beauty[neu][:: max(1, int(neu.sum()) // 100000)].mean(0) / np.maximum(albedo[neu][:: max(1, int(neu.sum()) // 100000)].mean(0), 1e-3)
            g = max(float(mrgb[1]), 1e-6); cast = float(mrgb.max() / max(mrgb.min(), 1e-6) - 1)
            M.update(color_cast=_f(cast, 3), cast_r_over_g=_f(mrgb[0] / g, 3), cast_b_over_g=_f(mrgb[2] / g, 3))
            if cast > T["cast_warn"] and not re.search(r"warm|cool|colou?r|gel|sunset|neon|night", shot + str(intent.get("mood", "")), re.I):
                issues.add("LIGHT_COLOR_CAST", "warn", "colour cast on neutral surfaces: R/G %.2f, B/G %.2f (grey-world on %.0f%% of the frame)" % (mrgb[0] / g, mrgb[2] / g, 100.0 * neu.sum() / npx),
                           {"action": "post_gain", "gain": [_f(g / max(float(mrgb[0]), 1e-6), 3), 1.0, _f(g / max(float(mrgb[2]), 1e-6), 3)], "rerender": "post"},
                           "neutralise light colours / env tint, or set post.gain; say so in intent shot (e.g. 'warm') if the cast is intended")
        # glossy metals need something to reflect
        for i in subj_ids:
            nd = node_of[i]
            if nd is None or counts[i] < max(300, 0.01 * npx) or (hull.get(i, 0) > 0 and counts[i] < 0.3 * hull[i]) or nd["metallic"] < 0.7 or nd["roughness"] > 0.35 or nd["transmission"] > 0.5:
                continue
            if not (objid == i).any():
                continue
            sp_ = L[objid == i]; r_ = pct(sp_, 99) / max(pct(sp_, 50), 1e-6)
            if r_ < T["spec_metal_ratio"] and pct(Yd[objid == i], 99) < 0.6:
                issues.add("LIGHT_NO_SPECULAR", "warn", "glossy metal '%s' shows no highlight (p99/median luminance %.1f, brightest %.2f): it will read as grey plastic" % (names[i], r_, pct(Yd[objid == i], 99)), None,
                           "give it something to reflect: a large softbox or strip light at the mirror angle, or a gradient/HDR environment")
                break

    # ============================================================ GEOMETRY
    gnodes = snodes if not sub_re else [n for n in nodes if not n["stage"]]   # geometry sanity always covers whole models
    if gnodes:
        glo = np.min([n["lo"] for n in gnodes], 0); ghi = np.max([n["hi"] for n in gnodes], 0)
        _geometry_checks(scene, nodes, gnodes, (glo + ghi) / 2, float(np.linalg.norm(ghi - glo)) or diag, floor_z, shot, issues, M)

    bfp = "%s.backface.npy" % prefix    # optional AOV: fraction of first hits on back faces
    if os.path.exists(bfp):
        try:
            bf = np.load(bfp, mmap_mode="r")[::S, ::S]
            if bf.shape[:2] == subj.shape and subj.any():
                M["backfacing_frac"] = _f(float(np.asarray(bf)[subj].mean()))
                if M["backfacing_frac"] > 0.15 and not scene.get("clip_plane"):
                    issues.add("GEOM_FLIPPED_NORMALS", "warn", "%.0f%% of the visible subject surface is seen from its back side: flipped normals, an inside-out mesh or the camera is inside the model" % (100 * M["backfacing_frac"]),
                               None, "recompute outward normals / fix triangle winding in the model, or move the camera outside")
        except Exception:
            pass

    # ============================================================ GLASS
    for i in range(nobj):
        nd = node_of[i]
        if counts[i] < 60 or is_stage[i]:
            continue
        m_ = None
        is_glass = nd is not None and nd["transmission"] > 0.5
        if not is_glass and nd is None or (nd is not None and nd["transmission"] <= 0.5 and str(names[i]).lower().startswith(("glass", "lens", "element"))):
            m_ = objid == i; is_glass = bool(float(albedo[m_].min()) > 0.995)
        if not is_glass:
            continue
        m_ = (objid == i) if m_ is None else m_
        if not m_.any():
            continue
        yv = Yd[m_]; blk = float((yv < 0.03).mean())
        k = max(3, int(H / 60)); ring = (cv2.dilate(m_.astype(np.uint8), np.ones((2 * k + 1, 2 * k + 1), np.uint8)) > 0) & ~m_
        rmed = float(np.median(Yd[ring])) if ring.any() else 0.0
        M["glass_black_frac"] = _f(max(M.get("glass_black_frac", 0), blk)); M["glass_objects"] = M.get("glass_objects", 0) + 1
        td = int(rs.get("transmission_depth", 32) or 32)
        if blk > T["glass_black_frac"] and rmed > T["glass_surround"]:
            issues.add("GLASS_BLACK", "error", "glass '%s' renders black (%.0f%% of its pixels < %.2f while its surroundings are %.2f): light paths end inside it (transmission_depth %d, max_depth %d)"
                       % (names[i], 100 * blk, 0.03, rmed, td, int(rs.get("max_depth", 6) or 6)),
                       {"action": "set_render", "transmission_depth": int(min(128, max(32, td * 4))), "max_depth": int(max(8, rs.get("max_depth", 6) or 6)), "rerender": "full"},
                       "raise render.transmission_depth (>= 2 per glass surface the ray crosses) and check absorption_dist is not tiny")
        elif pct(yv, 99) < rmed + 0.06 and blk <= T["glass_black_frac"]:
            issues.add("GLASS_NO_REFLECTION", "info", "glass '%s' shows no highlight or reflection (brightest %.2f vs surroundings %.2f): it may look like a hole" % (names[i], pct(yv, 99), rmed), None,
                       "add a light with reflect_visible:true placed at the mirror angle, or an environment with bright panels")

    # ============================================================ COMPOSITION
    if nsub_s and bb:
        ys_i, xs_i = np.nonzero(subj[::2, ::2])
        mx, my = xs_i.mean() * 2 / W, ys_i.mean() * 2 / H
        anchors = [(0.5, 0.5), (1 / 3, 1 / 3), (2 / 3, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 2 / 3)]
        dthird = min(math.hypot(mx - a, my - b) for a, b in anchors)
        negsp = 1.0 - nsub / float(npx)
        comp = 100 - 150 * dthird - 60 * max(0.0, abs(M["fill"] - fill_t) - 0.1) - (25 if cut and not macro else 0) - 40 * max(0.0, negsp - 0.97) / 0.03
        M.update(centroid_x=_f(mx, 3), centroid_y=_f(my, 3), thirds_distance=_f(dthird, 3), negative_space=_f(negsp, 3), balance_x=_f(mx - 0.5, 3), balance_y=_f(my - 0.5, 3),
                 composition_score=_f(max(0.0, min(100.0, comp)), 1))
    else:
        M["composition_score"] = 0.0
    return _finish(issues, M, objects, t0)


def _aslist(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _light_on_floor(light, P, alb):
    """Luminance an area light adds to upward-facing diffuse surfaces at the points P (N,3) with albedo `alb` (N,), unshadowed."""
    if light.get("type", "rect") not in ("rect", "disk") or "pos" not in light or "target" not in light:
        return np.zeros(len(P))
    pos = np.asarray(light["pos"], float); n = np.asarray(light["target"], float) - pos; n /= max(np.linalg.norm(n), 1e-9)
    d = P - pos; r2 = np.maximum((d * d).sum(1), 1e-9); r = np.sqrt(r2)
    E = float(light.get("power", 0) or 0) / math.pi * np.maximum(d @ n / r, 0) * np.maximum(-d[:, 2] / r, 0) / r2
    return alb * E / math.pi


def _separation_fix(scene, nodes, names, objid, ob, yi, yo, curve, L, depth, alb_l, S, cam, centre, diag, az, intent, mood):
    """Rim light (add or boost) and/or background tone change that separates the silhouette.

    The rim light also falls on the floor behind the subject, so its contribution is estimated first and the backdrop
    material is only lightened by what is still missing. Doing both at full strength blew the backdrop out."""
    fix = {"action": "separate", "rerender": "full"}; hints = []
    dark = max(yi, yo) < 0.3; bgi = intent.get("background")
    lights = scene.get("lights", []) or []; rim_new, rim_gain = None, 0.0
    if dark or yi <= yo:
        rim = [l for l in lights if RIM_RE.search(str(l.get("name", "")))]
        if rim:
            fix["scale_light"] = {"light": rim[0].get("name"), "factor": 2.5}; rim_new, rim_gain = rim[0], 1.5
            hints.append("boost the rim light '%s' 2.5x" % rim[0].get("name"))
        else:
            R = diag / 2
            pw = max([float(l.get("power", 0) or 0) for l in lights] + [60.0 * R * R]) * 1.5
            p = centre + ims.view_dir(az + 155.0, 45.0) * R * 3.2
            fix["add_light"] = {"type": "rect", "name": "qa_rim", "pos": _v(p), "target": _v(centre), "size": [_f(R * 1.6, 5), _f(R * 1.6, 5)], "power": _f(pw, 4)}
            rim_new, rim_gain = fix["add_light"], 1.0
            hints.append("add a rim light behind the subject opposite the camera")
    # background tone: lighten when both are dark (unless a dark background is wanted), darken when both are light
    lighten = dark or yo < 0.5
    if (lighten and bgi == "dark") or (not lighten and bgi == "light") or (lighten and mood == "low_key"):
        hints.append("background tone kept (%s requested)" % (bgi or mood))
    else:
        ids, cnt = np.unique(objid[ob], return_counts=True)
        top = int(ids[np.argmax(cnt)]) if ids.size else -1
        x_o = max(pct(L[ob], 50), 1e-6)
        y_t = min(0.85, max(yi, yo) + 0.28) if lighten else max(0.08, min(yi, yo) - 0.28)
        if lighten:
            band = ob & (objid == top) if top >= 0 else ob
            x_rim = 0.0
            if top >= 0 and rim_new is not None:
                py, px = np.nonzero(band); z = depth[py, px].astype(float)
                P = np.array([cam.unproject((a + 0.5) * S, (b + 0.5) * S, c) for a, b, c in zip(px, py, z)])
                x_rim = rim_gain * float(np.median(_light_on_floor(rim_new, P, alb_l[py, px])))
            # never lift the brightest part of the backdrop past display white
            room = curve.inv(0.9) / max(pct(L[objid == top], 95) + x_rim, 1e-6)
            factor = float(max(1.0, min(8.0, room, curve.inv(y_t) / (x_o + x_rim))))
        else:
            factor = float(max(0.12, min(0.67, curve.inv(y_t) / x_o)))
        if lighten and factor < 1.05:
            hints.append("backdrop material kept: %s" % ("it would clip" if room < 1.05 else "the rim light lifts it enough"))
            return (fix if len(fix) > 2 else None), "; ".join(hints)
        if top >= 0:
            nd = next((n for n in nodes if n["name"] == names[top]), None)
            if nd is not None and nd.get("material"):
                fix["scale_material"] = {"material": nd["material"], "factor": _f(factor, 3)}
                hints.append("%s the backdrop material '%s' by %.2fx" % ("lighten" if lighten else "darken", nd["material"], factor))
        else:
            fix["scale_background"] = {"factor": _f(factor, 3)}
            hints.append("%s env.background by %.2fx" % ("lighten" if lighten else "darken", factor))
    if len(fix) == 2:
        fix = None
    return fix, "; ".join(hints) or "change the backdrop tone or add a rim light"


def _geometry_checks(scene, nodes, snodes, centre, diag, floor_z, shot, issues, M):
    if not snodes:
        return
    exploded = bool(re.search(r"explod|float|levitat|hover|section", shot, re.I))
    models = sorted(set(n["model"] for n in snodes if n["model"] >= 0))
    zmin_all = min(n["lo"][2] for n in snodes)
    if floor_z is not None:
        M["floor_z"] = _f(floor_z, 6); M["subject_floor_gap_m"] = _f(zmin_all - floor_z, 6); M["subject_floor_gap_rel"] = _f((zmin_all - floor_z) / diag, 4)
        groups = [(mi, [n for n in snodes if n["model"] == mi]) for mi in models] + [(-1, [n]) for n in snodes if n["model"] < 0]
        for mi, grp in groups:
            if not grp:
                continue
            gap = min(n["lo"][2] for n in grp) - floor_z
            what = "model %d (%s)" % (mi, os.path.basename(scene["models"][mi].get("file", "?"))) if mi >= 0 else "primitive '%s'" % grp[0]["name"]
            fix = {"action": "snap_to_floor", "model": mi, "primitive": grp[0]["name"] if mi < 0 else None, "dz": _f(-gap, 6), "follow_camera": len(groups) == 1, "rerender": "full"}
            if gap > T["float_warn"] * diag and not exploded:
                issues.add("GEOM_FLOATING", "error" if gap > T["float_error"] * diag else "warn",
                           "%s floats %.4f m above the floor (%.0f%% of the subject size): lowest point z=%.4f, floor z=%.4f" % (what, gap, 100 * gap / diag, gap + floor_z, floor_z), fix,
                           "lower the model transform by %.4f m or raise the floor primitive" % gap)
            elif gap < -T["sunk_warn"] * diag and not exploded:
                issues.add("GEOM_SUNK", "error" if gap < -T["sunk_error"] * diag else "warn",
                           "%s is sunk %.4f m into the floor (%.0f%% of the subject size)" % (what, -gap, -100 * gap / diag), fix, "raise the model transform by %.4f m" % -gap)
    mir = [n["name"] for n in snodes if n["node_mirrored"]]
    if mir:
        issues.add("GEOM_MIRRORED_NODE", "warn", "%d node(s) have a mirroring transform (negative determinant): %s: the part is a mirror image, engraving/handedness is reversed" % (len(mir), ", ".join(mir[:6])), None,
                   "use a rotation instead of a negative scale in models[].nodes[name].transform")
    mm = sorted(set(n["model"] for n in snodes if n["mirrored"] and not n["node_mirrored"]))
    if mm:
        issues.add("GEOM_MIRRORED_MODEL", "warn", "model(s) %s have a mirroring transform (negative determinant): left/right are swapped and text reads backwards" % mm, None,
                   "use a rotation instead of a negative scale in models[].transform")
    if not exploded:
        det = []
        for n in snodes:
            if not n["moved"]:
                continue
            pad = 0.02 * diag
            if not any(o is not n and np.all(n["lo"] - pad <= o["hi"]) and np.all(n["hi"] + pad >= o["lo"]) for o in snodes):
                det.append(n["name"])
        if det:
            issues.add("GEOM_DETACHED_PART", "warn", "%d moved part(s) touch nothing else (floating free): %s" % (len(det), ", ".join(det[:6])), None,
                       "check models[].nodes[name].transform; pass intent shot 'exploded' if this is an exploded view")
    if len(models) > 1:
        dg = {mi: float(np.linalg.norm(np.max([n["hi"] for n in snodes if n["model"] == mi], 0) - np.min([n["lo"] for n in snodes if n["model"] == mi], 0))) for mi in models}
        big = max(dg.values())
        small = [mi for mi, d in dg.items() if d < T["scale_outlier"] * big]
        M["model_scale_ratio_min"] = _f(min(dg.values()) / max(big, 1e-12), 6)
        if small:
            issues.add("GEOM_SCALE_OUTLIER", "warn", "model(s) %s are < %.0f%% of the size of the largest model (%.4f m vs %.4f m): probably a unit mismatch (mm vs m)" % (small, 100 * T["scale_outlier"], min(dg.values()), big),
                       None, "scale the model transform (x1000 or x0.001) so all parts share metres")
    if len(snodes) <= 600:
        dup = []
        key = {}
        for n in snodes:
            if n["triangles"] <= 0:
                continue
            kq = (n["triangles"],) + tuple(np.round(np.r_[n["lo"], n["hi"]] / max(diag * 1e-4, 1e-12)).astype(np.int64))
            if kq in key and key[kq] != n["name"] + str(n["model"]):
                dup.append(n["name"])
            key[kq] = n["name"] + str(n["model"])
        if dup:
            issues.add("GEOM_DUPLICATE_NODE", "warn", "%d node(s) coincide exactly with another node of the same size and triangle count (z-fighting / double surfaces): %s" % (len(dup), ", ".join(dup[:6])), None,
                       "remove the duplicated model entry or hide one of the nodes")


def _finish(issues, M, objects, t0):
    ne = sum(1 for i in issues if i["severity"] == "error"); nw = sum(1 for i in issues if i["severity"] == "warn"); ni = len(issues) - ne - nw
    comp = float(M.get("composition_score", 0.0))
    score = 100.0 - (30 + 14 * (ne - 1) if ne else 0) - 6 * nw - 1 * ni - 0.12 * (100 - comp)
    if ne:
        score = min(score, 59.0)
    score = int(round(max(0.0, min(100.0, score))))
    order = {"error": 0, "warn": 1, "info": 2}
    issues = sorted(issues, key=lambda i: order.get(i["severity"], 3))
    if ne:
        summary = "FAIL (score %d): %d error(s), %d warning(s); first: %s - %s" % (score, ne, nw, issues[0]["code"], issues[0]["message"].split(":")[0][:110])
    elif nw:
        summary = "OK with %d warning(s) (score %d); first: %s - %s" % (nw, score, issues[0]["code"], issues[0]["message"].split(":")[0][:110])
    else:
        summary = "OK (score %d): exposure, framing, view, focus, separation and geometry checks passed" % score
    M["errors"], M["warnings"], M["infos"] = ne, nw, ni
    M["analysis_seconds"] = round(time.time() - t0, 3)
    return {"ok": ne == 0, "score": score, "summary": summary, "metrics": M, "issues": list(issues), "objects": objects}


def describe(report):
    """<= 12 lines of plain text for an LLM: verdict, the issues that matter with numbers and fixes, key metrics."""
    m = report.get("metrics", {}); lines = [report.get("summary", "")]
    iss = report.get("issues", [])
    shown = [i for i in iss if i["severity"] != "info"][:8]
    if len(shown) < 8:
        shown += [i for i in iss if i["severity"] == "info"][: min(2, 8 - len(shown))]
    for i in shown:
        fx = i.get("fix") or {}
        tag = {"error": "E", "warn": "W", "info": "i"}.get(i["severity"], "?")
        auto = " [autofix: %s, rerender %s]" % (fx.get("action"), fx.get("rerender", "full")) if fx else " [manual: %s]" % i["hint"][:90] if i.get("hint") else ""
        lines.append("[%s] %s: %s%s" % (tag, i["code"], i["message"][:200], auto))
    rest = len(iss) - len(shown)
    if rest > 0:
        lines.append("(+%d more issue(s) in the JSON report)" % rest)
    if "fill" in m:
        lines.append("frame: fill %.2f (target %.2f), centre offset %+.2f/%+.2f, view az %.0f el %.0f, subject %d px"
                     % (m.get("fill", 0), m.get("fill_target", 0), m.get("centre_offset_x", 0), m.get("centre_offset_y", 0), m.get("view_azimuth", 0), m.get("view_elevation", 0), m.get("subject_pixels", 0)))
    lines.append("light: key %.2f (target %.2f), subject median %.2f, clipped %.1f%%, crushed %.1f%%, separation %.2f, noise %.3f, sharp %.0f%%"
                 % (m.get("exposure_key", 0), m.get("exposure_key_target", 0), m.get("subject_median", 0), 100 * m.get("clip_frac_subject", m.get("clip_frac", 0)),
                    100 * m.get("crushed_frac_subject", m.get("crushed_frac", 0)), m.get("separation_mean", 0), max(m.get("noise_sigma_display", 0), 0), 100 * m.get("focus_sharp_frac", 1)))
    return "\n".join(lines[:12])


def analyze_file(scene_path, intent=None):
    scene = json.load(open(scene_path))
    scene.setdefault("_base_dir", os.path.dirname(os.path.abspath(scene_path)))
    out = scene.get("output", {}) or {}
    prefix = out.get("prefix")
    if prefix and not os.path.isabs(prefix):
        prefix = os.path.join(scene["_base_dir"], prefix)
    if out.get("image") and not os.path.isabs(out["image"]):
        scene["output"]["image"] = os.path.join(scene["_base_dir"], out["image"])
    return scene, analyze(scene, prefix or os.path.splitext(scene_path)[0], None, intent)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Setpiece render QA: prints the JSON report for a rendered core scene (needs output.prefix AOVs).")
    ap.add_argument("scene"); ap.add_argument("--intent", default=None, help="intent JSON string or file")
    ap.add_argument("--describe", action="store_true", help="print the <=12 line text summary instead of JSON")
    ap.add_argument("--fix", default=None, help="write the auto-fixed scene JSON here (then re-render or `setpiece_core post` as told on stderr)")
    a = ap.parse_args(argv)
    intent = None
    if a.intent:
        intent = json.load(open(a.intent)) if os.path.exists(a.intent) else json.loads(a.intent)
    scene, rep = analyze_file(a.scene, intent)
    print(describe(rep) if a.describe else json.dumps(rep, indent=1))
    if a.fix:
        from . import autofix
        new, rr = autofix.apply(scene, rep); new.pop("_base_dir", None)
        json.dump(new, open(a.fix, "w"), indent=1)
        sys.stderr.write("setpiece.qa: wrote %s, rerender=%s\n" % (a.fix, rr))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
