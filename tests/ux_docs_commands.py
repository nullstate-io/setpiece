#!/usr/bin/env python3
"""Docs check: every scene block and every `python3 -m setpiece ...` command printed in the AI-facing docs must work.

  * ```json / ```jsonc blocks that contain "subject" are resolved through the `--dry-run` path (no tracing);
  * `python3 -m setpiece render|quick ...` lines are run with `--dry-run` appended;
  * `spec`, `info`, `materials` lines are run as printed;
  * `turntable`, `sheet`, `regrade`, `check`, `doctor` lines are parsed with the real argument parser (flags must exist).

    python3 tests/ux_docs_commands.py [files...]        default: SKILL.md README.md docs/GUIDE.md docs/TUTORIAL.md docs/COOKBOOK.md docs/TROUBLESHOOTING.md
    python3 tests/ux_docs_commands.py --render [files...]   also TRACE every scene block at preview quality, 360 px wide
                                                            (images in out/ux_docs/; a few minutes)
Exit code 0 = all pass. About 15 s without --render.
"""
import io, json, os, re, shlex, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from setpiece import scene as SC, cli   # noqa: E402

DEFAULT = ["SKILL.md", "README.md", "docs/GUIDE.md", "docs/TUTORIAL.md", "docs/COOKBOOK.md", "docs/TROUBLESHOOTING.md"]
BAD = ("unknown_", "name_corrected", "material_rule_unused", "effect_skipped", "effect_option_ignored", "numbers_as_strings", "angle_looks_like_radians")


def blocks(text):
    for m in re.finditer(r"```(\w*)\n(.*?)```", text, re.S):
        yield m.group(1).lower(), m.group(2)


def run_cli(argv):
    """-> (exit code, parsed stdout JSON or None, raw stdout)"""
    r = subprocess.run([sys.executable, "-m", "setpiece"] + argv, capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, SETPIECE_THREADS="1"))
    try:
        return r.returncode, json.loads(r.stdout), r.stdout
    except ValueError:
        return r.returncode, None, r.stdout


def main():
    args = [a_ for a_ in sys.argv[1:] if a_ != "--render"]
    do_render = "--render" in sys.argv[1:]
    files = args or [f for f in DEFAULT if os.path.exists(os.path.join(ROOT, f))]
    rows = []

    def add(src, what, ok, detail=""):
        rows.append((src, what, ok, detail))
    for f in files:
        text = open(os.path.join(ROOT, f)).read()
        n_scene = 0
        for lang, body in blocks(text):
            if lang in ("json", "jsonc") and re.search(r'"subject"\s*:', body) and '"status"' not in body:
                n_scene += 1
                label = "scene block %d" % n_scene
                try:
                    spec = SC.parse_text(body, "%s#%d" % (f, n_scene))
                    spec.pop("animation", None)
                    eff = spec.get("effects")
                    shot = SC.S.SHOTS.get(spec.get("shot", "hero"), {})
                    if shot.get("grid"):
                        spec = dict(spec, shot="macro"); spec["view"] = {k: v for k, v in (spec.get("view") or {}).items() if k != "targets"}
                    r = SC.resolve(dict(spec, quality="preview", output=os.path.join(ROOT, "out", "ux_docs_tmp.png")), ROOT, do_prepass=False)
                    bad = [w for w in r["warnings"] if any(str(w.get("code", "")).startswith(b) for b in BAD)]
                    add(f, label, not bad, "; ".join("%s: %s" % (w["code"], str(w.get("message"))[:120]) for w in bad))
                    if do_render:
                        full = SC.parse_text(body, f); full.pop("animation", None)
                        w0, h0 = SC._size(full, SC.S.SHOTS.get(full.get("shot", "hero"), {}))
                        full.update(quality="preview", size=[1060, max(48, int(round(1060.0 * h0 / w0)))], keep_aovs=False,
                                    output=os.path.join(ROOT, "out", "ux_docs", "%s_%02d.png" % (os.path.splitext(os.path.basename(f))[0].lower(), n_scene)))
                        res, code = SC.render(full, ROOT)
                        okr = bool(res.get("ok")) and code in (0, 3)
                        add(f, label + " (render)", okr, "status=%s %s" % (res.get("status"), json.dumps(res.get("error") or [i["code"] for i in (res.get("qa") or {}).get("issues", []) if i.get("severity") == "error"])[:160]))
                except SC.SpecError as e:
                    add(f, label, False, "%s: %s" % (e.payload.get("code"), str(e)[:160]))
                except Exception as e:
                    add(f, label, False, "%s: %s" % (type(e).__name__, str(e)[:160]))
            elif lang in ("sh", "bash", "shell", ""):
                for line in body.splitlines():
                    line = line.split("   #")[0].strip()
                    m = re.match(r"(?:SETPIECE_THREADS=\d+\s+)?(?:nice\s+)?python3 -m setpiece\s+(.*)$", line)
                    if not m:
                        continue
                    try:
                        argv = shlex.split(m.group(1))
                    except ValueError as e:
                        add(f, line[:70], False, "shlex: %s" % e); continue
                    cmd = argv[0]
                    if cmd in ("render", "quick"):
                        if "--dry-run" not in argv:
                            argv.append("--dry-run")
                        code, js, raw = run_cli(argv)
                        ok = code == 0 and isinstance(js, dict) and js.get("ok") is True
                        bad = [w.get("code") for w in (js or {}).get("warnings", []) if any(str(w.get("code", "")).startswith(b) for b in BAD)] if ok else []
                        add(f, line[:90], ok and not bad, "" if ok and not bad else (json.dumps((js or {}).get("error") or bad)[:200] or raw[:200]))
                    elif cmd in ("spec", "info", "materials"):
                        code, js, raw = run_cli(argv)
                        ok = code == 0 and (cmd == "spec" and "--json" not in argv and len(raw) > 40 or isinstance(js, dict) and js.get("ok") is not False)
                        add(f, line[:90], bool(ok), "" if ok else raw[:200])
                    elif cmd in cli.COMMANDS:
                        try:
                            old = sys.stderr; sys.stderr = io.StringIO()
                            try:
                                cli.build_parser().parse_args(argv)
                            finally:
                                sys.stderr = old
                            add(f, line[:90], True, "(arguments parsed only)")
                        except BaseException as e:
                            add(f, line[:90], False, "argument error: %s" % e)
                    else:
                        add(f, line[:90], False, "unknown setpiece command '%s'" % cmd)
    fails = [r for r in rows if not r[2]]
    per = {}
    for src, what, ok, detail in rows:
        c = per.setdefault(src, [0, 0]); c[0 if ok else 1] += 1
    for src, c in per.items():
        print("%-28s %3d ok  %3d fail" % (src, c[0], c[1]))
    for src, what, ok, detail in fails:
        print("FAIL %s: %s -> %s" % (src, what, detail))
    print("%s (%d checks)" % ("PASS" if not fails else "FAIL", len(rows)))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
