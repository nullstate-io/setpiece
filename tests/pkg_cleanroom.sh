#!/bin/sh
# Clean-room installation test.        sh tests/pkg_cleanroom.sh [dist/setpiece-<version>.tar.gz]
# Unpacks the source archive into an empty temporary directory, runs install.sh there (native build; add
# SETPIECE_PORTABLE=1 to test the portable build), then checks: doctor JSON, the CLI, one tiny render of a generated sample
# model, the MCP server handshake, no absolute paths of the build machine, nothing written outside the unpacked tree.
# The environment is scrubbed of SETPIECE_* variables and PYTHONPATH so that nothing leaks in from the source checkout.
# SETPIECE_CLEANROOM_KEEP=1 keeps the temporary directory. Exit code 0 = all expectations met.
set -u
SRC=$(cd "$(dirname "$0")/.." && pwd)
TARBALL=${1:-$(ls -t "$SRC"/dist/setpiece-[0-9]*.tar.gz 2>/dev/null | head -n 1)}
[ -n "$TARBALL" ] && [ -f "$TARBALL" ] || { echo "cleanroom: no archive found: run 'sh scripts/package.sh' first" >&2; exit 2; }
case "$TARBALL" in /*) ;; *) TARBALL="$(pwd)/$TARBALL" ;; esac
PORTABLE=${SETPIECE_PORTABLE:-0}
JOBS_KEEP=${JOBS:-}
THREADS_KEEP=${SETPIECE_THREADS:-2}
for v in $(env | sed -n 's/^\(SETPIECE_[A-Z_]*\)=.*/\1/p'); do
    case "$v" in SETPIECE_CLEANROOM_KEEP) ;; *) unset "$v" ;; esac
done
unset PYTHONPATH
export SETPIECE_THREADS=$THREADS_KEEP SETPIECE_NO_CACHE=1
[ -n "$JOBS_KEEP" ] && export JOBS=$JOBS_KEEP
PYTHON=${PYTHON:-python3}

ROOM=$(mktemp -d "${TMPDIR:-/tmp}/setpiece_cleanroom.XXXXXX")
FAIL=0
pass() { echo "  ok    $*"; }
fail() { echo "  FAIL  $*"; FAIL=$((FAIL + 1)); }
expect() { if eval "$2" >/dev/null 2>&1; then pass "$1"; else fail "$1"; fi; }
cleanup() { if [ "${SETPIECE_CLEANROOM_KEEP:-0}" = "1" ]; then echo "cleanroom: kept $ROOM"; else rm -rf "$ROOM"; fi; }
trap cleanup EXIT

echo "cleanroom: $TARBALL -> $ROOM"
tar -xzf "$TARBALL" -C "$ROOM" || { echo "cleanroom: cannot unpack"; exit 1; }
DIR=$(find "$ROOM" -mindepth 1 -maxdepth 1 -type d | head -n 1)
cd "$DIR" || exit 1

echo "[archive contents]"
for f in LICENSE VERSION Makefile install.sh pyproject.toml MANIFEST.txt core/Makefile core/main.c core/setpiece.h core/third_party/cgltf.h core/third_party/LICENSES.md \
         setpiece/__init__.py setpiece/cli.py setpiece/core.py setpiece/scene.py setpiece/mcp_server.py setpiece/doctor.py setpiece/data/looks.json scripts/build_core.sh scripts/package.sh \
         docs/INSTALL.md docs/MCP.md docs/SCENE_SPEC.md mcp/setpiece.mcp.json tests/mcp_client_test.py tests/pkg_sample_model.py bin/setpiece; do
    [ -f "$f" ] && pass "has $f" || fail "missing $f"
done
for d in build out status dist models .git; do
    [ ! -e "$d" ] && pass "no $d/ in the archive" || fail "$d/ must not be in the archive"
done
BIG=$(find . -type f -size +2048k | head -n 5)
[ -z "$BIG" ] && pass "no file over 2 MB" || fail "large files in the archive: $BIG"
NPYC=$(find . -name '*.pyc' -o -name '*.o' -o -name '*.npy' | head -n 3)
[ -z "$NPYC" ] && pass "no build products (*.pyc, *.o, *.npy)" || fail "build products in the archive: $NPYC"
HARD=$(grep -rIl "/home/claude" setpiece core bin mcp install.sh Makefile pyproject.toml scripts/build_core.sh scripts/package.sh 2>/dev/null | head -n 10)
[ -z "$HARD" ] && pass "no /home/claude paths in setpiece/, core/, bin/, mcp/, install.sh, Makefile, build + package scripts" || fail "absolute build-machine paths in: $(echo $HARD)"
for d in scripts docs examples scenes tests; do
    n=$(grep -rIl "/home/claude" "$d" 2>/dev/null | wc -l | tr -d ' ')
    [ "$n" = "0" ] || echo "  note  $n file(s) under $d/ mention /home/claude (showcase scenes and tests written on the build machine; not used by the package itself)"
done

echo "[install.sh]"
if SETPIECE_PORTABLE=$PORTABLE SETPIECE_SKIP_PIP=1 PYTHON=$PYTHON sh ./install.sh > "$ROOM/install.log" 2>&1; then pass "install.sh exit 0"; else fail "install.sh failed (log below)"; tail -n 30 "$ROOM/install.log"; fi
grep -E "building core with|core built|Setpiece is installed" "$ROOM/install.log" | sed 's/^/        /'
expect "build/setpiece_core exists and is executable" "[ -x build/setpiece_core ]"
expect "build record written" "grep -q cflags build/setpiece_core.buildinfo.json"
T0=$(date +%s)
if SETPIECE_PORTABLE=$PORTABLE SETPIECE_SKIP_PIP=1 PYTHON=$PYTHON sh ./install.sh > "$ROOM/install2.log" 2>&1; then pass "install.sh second run exit 0 ($(( $(date +%s) - T0 )) s)"; else fail "second install.sh run failed"; tail -n 15 "$ROOM/install2.log"; fi
expect "install.sh is idempotent: the second run compiled nothing" "! grep -qE 'rebuilding|-c [a-z_/]*\\.c -o' '$ROOM/install2.log'"
if [ "$PORTABLE" = "1" ]; then
    expect "portable build: recorded flags have -march=x86-64-v2 (or generic), not native" "grep -q '\"portable\": true' build/setpiece_core.buildinfo.json && ! grep -q 'march=native' build/setpiece_core.buildinfo.json"
else
    expect "native build: recorded flags have -march=native (or -mcpu=native)" "grep -qE 'm(arch|cpu)=native' build/setpiece_core.buildinfo.json"
fi

echo "[doctor]"
$PYTHON -m setpiece doctor --json > "$ROOM/doctor.json" 2> "$ROOM/doctor.err"
DRC=$?
[ $DRC -eq 0 ] && pass "setpiece doctor --json exit 0" || { fail "setpiece doctor exit $DRC"; cat "$ROOM/doctor.err"; }
$PYTHON - "$ROOM/doctor.json" "$DIR" "$PORTABLE" <<'PY' || FAIL=$((FAIL + 1))
import json, os, sys
d = json.load(open(sys.argv[1])); root = os.path.realpath(sys.argv[2]); bad = 0
def chk(c, what):
    global bad
    print("  %s %s" % ("ok   " if c else "FAIL ", what)); bad += 0 if c else 1
by = {c["check"]: c for c in d["checks"]}
chk(d.get("ok") is True, "doctor ok == true")
chk(os.path.realpath(d["core"]["path"]) == os.path.join(root, "build", "setpiece_core"), "core binary is the clean-room build: %s" % d["core"]["path"])
chk(bool(d["core"]["build"].get("cflags")), "build flags reported: %s %s" % (d["core"]["build"].get("cc_version", ""), d["core"]["build"].get("cflags")))
want_portable = len(sys.argv) > 3 and sys.argv[3] == "1"
chk(bool(d["core"]["build"].get("portable")) == want_portable, "doctor sees a %s build" % ("portable" if want_portable else "native"))
chk(len(d["cpu"].get("features", [])) > 0, "CPU features reported: %s" % " ".join(d["cpu"].get("features", [])))
sm = d.get("smoke_render") or {}
chk(sm.get("ok") and 0.3 < sm.get("seconds", 0) < 60 and (sm.get("mrays_per_s") or 0) > 0, "smoke render: %.2f s, %s Mrays/s" % (sm.get("seconds", -1), sm.get("mrays_per_s")))
for k in ("python_numpy", "python_PIL", "core_procs", "material_library", "output_dir_writable"):
    chk(by.get(k, {}).get("ok") is True, "check %s: %s" % (k, by.get(k, {}).get("detail", "missing")[:90]))
chk("ffmpeg" in by, "ffmpeg reported: %s" % by.get("ffmpeg", {}).get("detail", "")[:70])
chk(all(("python_" + m) in by for m in ("cv2", "trimesh", "scipy", "skimage", "oidn", "yaml")), "optional modules reported: " + ", ".join("%s=%s" % (m, "yes" if by.get("python_" + m, {}).get("ok") else "no") for m in ("yaml", "cv2", "trimesh", "scipy", "skimage", "oidn")))
sys.exit(1 if bad else 0)
PY

echo "[cli + tiny render]"
expect "setpiece spec prints the manual" "$PYTHON -m setpiece spec | grep -q 'MINIMAL SCENE'"
expect "bin/setpiece launcher works from another directory" "(cd / && '$DIR/bin/setpiece' spec shots | grep -q hero)"
$PYTHON tests/pkg_sample_model.py out/sample/setpiece_sample.glb > /dev/null 2>&1 && pass "sample model generated" || fail "tests/pkg_sample_model.py failed"
$PYTHON -m setpiece info out/sample/setpiece_sample.glb > "$ROOM/info.json" 2>/dev/null
expect "setpiece info: 3 nodes, 3 auto-assigned materials" "$PYTHON -c \"import json; d = json.load(open('$ROOM/info.json')); assert d['ok'] and d['node_count'] == 3 and len(d['auto_materials']) == 3, d\""
$PYTHON -m setpiece quick out/sample/setpiece_sample.glb --quality draft --size 480 -o out/clean.png > "$ROOM/render.json" 2> "$ROOM/render.err"
RRC=$?
{ [ $RRC -eq 0 ] || [ $RRC -eq 3 ]; } && pass "setpiece quick exit $RRC (0 = ok, 3 = rendered with QA findings)" || { fail "setpiece quick exit $RRC"; tail -n 8 "$ROOM/render.err"; }
$PYTHON - "$ROOM/render.json" "$DIR" <<'PY' || FAIL=$((FAIL + 1))
import json, os, struct, sys
d = json.load(open(sys.argv[1])); root = os.path.realpath(sys.argv[2]); bad = 0
def chk(c, what):
    global bad
    print("  %s %s" % ("ok   " if c else "FAIL ", what)); bad += 0 if c else 1
img = d.get("image") or ""
chk(d.get("ok") is True and os.path.isfile(img), "render ok, image exists: %s" % img)
chk(os.path.realpath(img).startswith(root + os.sep), "image is inside the clean room")
if os.path.isfile(img):
    b = open(img, "rb").read(24)
    w, h = struct.unpack(">II", b[16:24])
    chk(b[:8] == b"\x89PNG\r\n\x1a\n" and [w, h] == d.get("size"), "valid PNG, %dx%d as reported" % (w, h))
    from PIL import Image, ImageStat
    st = ImageStat.Stat(Image.open(img).convert("RGB"))
    chk(8 < sum(st.mean) / 3 < 245 and max(st.stddev) > 4, "image is not blank (mean %.0f, stddev %.0f)" % (sum(st.mean) / 3, max(st.stddev)))
s = d.get("stats") or {}
chk((s.get("triangles") or 0) > 4000 and 0.2 < (s.get("coverage") or 0) <= 1.0, "stats: %s triangles, coverage %s, %s Mrays/s" % (s.get("triangles"), s.get("coverage"), s.get("mrays_per_s")))
chk(isinstance(d.get("seconds"), dict) and d["seconds"].get("total", 0) > 0, "timings: %s" % d.get("seconds"))
qa = d.get("qa")
chk(qa is None or isinstance(qa.get("issues"), list), "qa: %s" % ("not available (opencv missing)" if qa is None else "ok=%s score=%s issues=%s" % (qa.get("ok"), qa.get("score"), [i.get("code") for i in qa["issues"]])))
sys.exit(1 if bad else 0)
PY

echo "[mcp server]"
printf '%s\n%s\n%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"cleanroom","version":"1"}}}' \
    '{"jsonrpc":"2.0","method":"notifications/initialized"}' '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
    | SETPIECE_OUT="$DIR/out/mcp" $PYTHON -m setpiece.mcp_server > "$ROOM/mcp.out" 2> "$ROOM/mcp.err"
expect "MCP: initialize + tools/list answer with 2 well-formed lines and 10 tools" "$PYTHON -c \"
import json
L = [json.loads(l) for l in open('$ROOM/mcp.out')]
assert len(L) == 2 and L[0]['result']['serverInfo']['name'] == 'setpiece' and len(L[1]['result']['tools']) == 10, L\""
if SETPIECE_OUT="$DIR/out/mcp" $PYTHON tests/mcp_client_test.py out/sample/setpiece_sample.glb > "$ROOM/mcp_test.log" 2>&1; then pass "tests/mcp_client_test.py: $(tail -n 1 "$ROOM/mcp_test.log")"; else fail "tests/mcp_client_test.py"; grep -E "FAIL" "$ROOM/mcp_test.log" | head -n 12; fi

echo "[hygiene]"
expect "pip metadata: pyproject.toml parses and names the console script" "$PYTHON -c \"
import sys
try:
    import tomllib
except ImportError:
    sys.exit(0)
d = tomllib.load(open('pyproject.toml', 'rb')); assert d['project']['scripts']['setpiece'] == 'setpiece.cli:main'\""
OUTSIDE=$(find "$ROOM" -mindepth 1 -maxdepth 1 ! -name "$(basename "$DIR")" ! -name '*.log' ! -name '*.json' ! -name '*.err' ! -name '*.out' | head -n 3)
[ -z "$OUTSIDE" ] && pass "nothing unexpected written next to the unpacked tree" || fail "unexpected files: $OUTSIDE"

echo
if [ $FAIL -eq 0 ]; then echo "cleanroom: PASS"; else echo "cleanroom: $FAIL expectation(s) FAILED"; fi
exit $FAIL
