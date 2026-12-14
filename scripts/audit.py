#!/usr/bin/env python3
"""Feature audit: render every named feature once and check that it works and that it changes the picture.

    python3 scripts/audit.py                 # everything (about 10 minutes on 2 cores)
    python3 scripts/audit.py --only stages,rigs
    python3 scripts/audit.py --quick         # skip the 316 material presets

For every shot, stage, lighting rig, environment, look, tonemap, volume effect, particle effect and built set it
renders a small draft of a sample model, and records
  * whether the render succeeded and what `status` the result carries,
  * warnings that mean the name was not understood (unknown_*, name_corrected, *_failed),
  * whether the image is finite and not black,
  * how much the image differs from the same scene WITHOUT the feature (a feature that changes nothing is broken).
Every material preset is rendered on a sample model at preview quality with the same checks.

Writes out/audit/audit.json, out/audit/AUDIT.md and one contact sheet per category (out/audit/sheet_<category>.png):
the sheets are meant to be LOOKED at; the numbers only catch features that are dead, black or not understood.
Exit code 0 when nothing failed, 1 otherwise.
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np                     # noqa: E402
from PIL import Image                  # noqa: E402

from setpiece import scene as SC       # noqa: E402
from setpiece import shots, stages, rigs, volumes, particles, sets, materials   # noqa: E402

OUT = os.path.join(ROOT, "out", "audit")
BAD_WARNINGS = ("unknown_", "name_corrected", "_failed", "internal_error", "model_not_found", "bad_value")
PISTOL, CAT, BUST = "models/samples/m1911.glb", "models/samples/cat.glb", "models/samples/bust.glb"


def _names(x):
    out = []
    for e in (x if isinstance(x, (list, tuple)) else list(x)):
        out.append(e if isinstance(e, str) else e.get("name"))
    return out


def load(path):
    try:
        return np.asarray(Image.open(path).convert("RGB"), np.float32) / 255.0
    except Exception:
        return None


def run(cat, name, spec, base_img=None, quality="draft", min_diff=0.004):
    """Render one audit cell. -> row dict."""
    out = os.path.join(OUT, cat, name + ".png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    row = {"category": cat, "name": name, "image": os.path.relpath(out, ROOT), "problems": []}
    t0 = time.time()
    try:
        res, code = SC.render(dict(spec), ROOT, quality=quality, out=out)
    except SC.SpecError as e:
        row.update(ok=False, status="spec_error", seconds=round(time.time() - t0, 2))
        row["problems"].append("scene rejected: %s" % e)
        return row
    except Exception as e:   # an internal error is a finding, not a reason to stop the audit
        row.update(ok=False, status="exception", seconds=round(time.time() - t0, 2))
        row["problems"].append("%s: %s" % (type(e).__name__, e))
        return row
    row.update(ok=bool(res.get("ok")), status=res.get("status"), seconds=round(time.time() - t0, 2), exit_code=code)
    if not res.get("ok"):
        row["problems"].append("render failed: %s" % json.dumps(res.get("error"))[:200])
        return row
    for w in res.get("warnings") or []:
        c = str(w.get("code", ""))
        if any(b in c for b in BAD_WARNINGS):
            row["problems"].append("warning %s: %s" % (c, str(w.get("message", ""))[:140]))
    qa = res.get("qa") or {}
    errs = [i["code"] for i in qa.get("issues", []) if i.get("severity") == "error"]
    row["qa_errors"] = errs
    row["qa_warnings"] = [i["code"] for i in qa.get("issues", []) if i.get("severity") == "warn"]
    img = load(out)
    if img is None:
        row["problems"].append("no image written")
        return row
    row["mean"] = round(float(img.mean()), 4)
    row["std"] = round(float(img.std()), 4)
    if not np.isfinite(img).all():
        row["problems"].append("image has non-finite pixels")
    if img.mean() < 0.004:
        row["problems"].append("image is black (mean %.4f)" % img.mean())
    if img.std() < 0.002:
        row["problems"].append("image is flat (std %.4f)" % img.std())
    if base_img is not None and base_img.shape == img.shape:
        d = float(np.abs(img - base_img).mean())
        row["diff_vs_baseline"] = round(d, 4)
        if d < min_diff:
            row["problems"].append("no visible effect (mean difference to the baseline %.4f < %.4f)" % (d, min_diff))
    return row


def sheet(cat, rows, cols=6, cell=(360, 240)):
    """Labelled contact sheet of one category."""
    try:
        from PIL import ImageDraw
        rows = [r for r in rows if os.path.exists(os.path.join(ROOT, r["image"]))]
        if not rows:
            return None
        n = len(rows); cols = min(cols, n); lines = (n + cols - 1) // cols
        W, H = cell; pad = 22
        im = Image.new("RGB", (cols * W, lines * (H + pad)), (24, 24, 24)); dr = ImageDraw.Draw(im)
        for i, r in enumerate(rows):
            x, y = (i % cols) * W, (i // cols) * (H + pad)
            c = Image.open(os.path.join(ROOT, r["image"])).convert("RGB")
            c.thumbnail((W, H)); im.paste(c, (x + (W - c.size[0]) // 2, y + (H - c.size[1]) // 2))
            bad = bool(r["problems"]) or bool(r.get("qa_errors"))
            dr.text((x + 4, y + H + 4), ("! " if bad else "") + r["name"], fill=(255, 120, 100) if r["problems"] else (255, 210, 120) if bad else (220, 220, 220))
        p = os.path.join(OUT, "sheet_%s.png" % cat); im.save(p)
        return os.path.relpath(p, ROOT)
    except Exception as e:
        print("sheet %s failed: %s" % (cat, e), file=sys.stderr)
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="", help="comma-separated categories")
    ap.add_argument("--quick", action="store_true", help="skip the material presets")
    ap.add_argument("--size", default="720x480")
    a = ap.parse_args()
    only = set(filter(None, a.only.split(",")))
    W, H = [int(v) for v in a.size.split("x")]
    os.makedirs(OUT, exist_ok=True)
    SC.log = lambda *args, **kw: None   # keep the audit output to one line per feature
    base = {"subject": PISTOL, "shot": "hero", "size": [W, H]}   # default QA: the audit shows what a caller gets
    rows, t_start = [], time.time()

    def want(c):
        return not only or c in only

    def cat_run(cat, items, make, base_spec=None, **kw):
        if not want(cat):
            return
        b = None
        if base_spec is not None:
            r0 = run(cat, "_baseline", base_spec, **{k: v for k, v in kw.items() if k == "quality"})
            b = load(os.path.join(ROOT, r0["image"]))
        got = []
        for n in items:
            r = run(cat, n, make(n), b, **kw); got.append(r); rows.append(r)
            print("%-12s %-28s %-17s %5.1fs %s" % (cat, n, r.get("status"), r.get("seconds", 0), "; ".join(r["problems"]) or ""), flush=True)
        r_ = sheet(cat, got)
        if r_:
            print("  sheet: %s" % r_, flush=True)

    env_names = list(json.load(open(os.path.join(ROOT, "setpiece", "data", "envs.json")))["envs"]) + [n for n in SC.BUILTIN_ENVS]
    look_names = list(json.load(open(os.path.join(ROOT, "setpiece", "data", "looks.json")))["looks"]) + [n for n in SC.BUILTIN_LOOKS]
    rig_names = sorted(set(_names(rigs.list_rigs())) | set(SC.BUILTIN_RIGS))
    seen = set()
    env_names = [n for n in env_names if not (n in seen or seen.add(n))]
    seen = set()
    look_names = [n for n in look_names if not (n in seen or seen.add(n))]

    cat_run("shots", [n for n in shots.SHOTS], lambda n: dict(base, shot=n))
    cat_run("stages", [n for n in stages.STAGES], lambda n: dict(base, stage=n), dict(base, stage="seamless_grey"), min_diff=0.0)
    cat_run("rigs", rig_names, lambda n: dict(base, lighting=n))
    cat_run("environments", env_names, lambda n: dict(base, environment=n, stage="mirror_floor"))
    cat_run("looks", look_names, lambda n: dict(base, look=n), dict(base, look="neutral"), min_diff=0.0)
    cat_run("tonemaps", list(SC.TONEMAPS), lambda n: dict(base, post={"tonemap": n}))
    dark = dict(base, stage="seamless_charcoal", lighting="product_dark")
    cat_run("volumes", _names(volumes.list_effects()), lambda n: dict(dark, effects=[{"type": n}]), dark)
    cat_run("particles", _names(particles.list_effects()), lambda n: dict(dark, effects=[{"type": n}]), dark, min_diff=0.0015)
    cat_run("sets", _names(sets.list_sets()), lambda n: dict(base, set=n))
    cat_run("subjects", ["m1911", "cat", "bust", "car", "bat", "m16", "camera_body", "camera_lens"],
            lambda n: dict(base, subject={"m16": "models/m16/m16.glb", "camera_body": "models/camera_body/camera_body.glb",
                                          "camera_lens": "models/camera_lens/camera_lens.glb"}.get(n, "models/samples/%s.glb" % n)))
    cat_run("features", ["exploded_auto", "section_x", "section_auto", "hide_nodes", "two_subjects", "transparent_stage", "time_limit", "ortho_view", "shallow_dof", "two_effects"],
            lambda n: {"exploded_auto": dict(base, subject="models/m16/m16.glb", shot="exploded"),
                       "section_x": dict(base, subject="models/camera_lens/camera_lens.glb", section="x"),
                       "section_auto": dict(base, subject="models/camera_lens/camera_lens.glb", shot="section"),
                       "hide_nodes": dict(base, subject="models/m16/m16.glb", hide=["^sling_"]),
                       "two_subjects": dict(base, subject=["models/camera_body/camera_body.glb", "models/camera_lens/camera_lens.glb"]),
                       "transparent_stage": dict(base, stage="transparent"),
                       "time_limit": dict(base, time_limit=2),
                       "ortho_view": dict(base, view={"ortho": True}),
                       "shallow_dof": dict(base, view={"dof": "shallow"}),
                       "two_effects": dict(dark, effects=[{"type": "haze"}, {"type": "sparks"}, {"type": "dust_motes"}])}[n])
    if not a.quick:
        mat_base = {"subject": CAT, "shot": "three_quarter", "size": [540, 540], "qa": False}
        cat_run("materials", sorted(materials.names()), lambda n: dict(mat_base, materials={"*": n}), quality="preview")

    failed = [r for r in rows if r["problems"]]
    qa_err = [r for r in rows if r.get("qa_errors") and not r["problems"]]
    summary = {"seconds": round(time.time() - t_start, 1), "cells": len(rows), "failed": len(failed), "qa_errors_only": len(qa_err),
               "by_category": {}}
    for r in rows:
        c = summary["by_category"].setdefault(r["category"], {"cells": 0, "failed": 0, "qa_errors": 0, "seconds": 0.0})
        c["cells"] += 1; c["failed"] += bool(r["problems"]); c["qa_errors"] += bool(r.get("qa_errors")); c["seconds"] = round(c["seconds"] + r.get("seconds", 0), 1)
    json.dump({"summary": summary, "rows": rows}, open(os.path.join(OUT, "audit.json"), "w"), indent=1)
    md = ["# Feature audit", "", "%d features rendered in %.0f s; %d failed, %d more with QA errors on their default settings." % (len(rows), summary["seconds"], len(failed), len(qa_err)), "",
          "| category | features | failed | QA errors | seconds |", "|---|---|---|---|---|"]
    for c, v in summary["by_category"].items():
        md.append("| %s | %d | %d | %d | %.0f |" % (c, v["cells"], v["failed"], v["qa_errors"], v["seconds"]))
    if failed:
        md += ["", "## Failed", ""] + ["- `%s / %s`: %s" % (r["category"], r["name"], "; ".join(r["problems"])) for r in failed]
    if qa_err:
        md += ["", "## QA errors on default settings", ""] + ["- `%s / %s`: %s" % (r["category"], r["name"], ", ".join(r["qa_errors"])) for r in qa_err]
    open(os.path.join(OUT, "AUDIT.md"), "w").write("\n".join(md) + "\n")
    print("\n".join(md[2:3]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
