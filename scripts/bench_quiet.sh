#!/bin/bash
# Wall-clock benchmark for a quiet machine: runs each showpiece at draft and standard through the front end.
# usage: scripts/bench_quiet.sh [out_dir]
cd "$(dirname "$0")/.."
OUT=${1:-out/bench}; mkdir -p "$OUT"
loadavg() { if [ -r /proc/loadavg ]; then cut -d' ' -f1-3 /proc/loadavg; else sysctl -n vm.loadavg 2>/dev/null | tr -d '{}' | awk '{print $1, $2, $3}'; fi; }   # Linux, else macOS / BSD
echo "load before: $(loadavg)" | tee "$OUT/bench.txt"
run() { # name quality scene-json-or-args...
  local name=$1 q=$2; shift 2
  local t0=$(date +%s.%N)
  python3 -m setpiece "$@" --quality "$q" --out "$OUT/${name}_$q.png" > "$OUT/${name}_$q.json" 2> "$OUT/${name}_$q.err"
  local t1=$(date +%s.%N)
  python3 - "$OUT/${name}_$q.json" "$name" "$q" "$t0" "$t1" <<'PY' | tee -a "$OUT/bench.txt"
import json, sys
try:
    d = json.load(open(sys.argv[1])); s = d.get("seconds", {}); st = d.get("stats", {})
    print(f"{sys.argv[2]:14s} {sys.argv[3]:9s} wall {float(sys.argv[5])-float(sys.argv[4]):7.1f} s | render {s.get('render')} s total {s.get('total')} s | size {d.get('size')} spp {st.get('mean_spp')} Mrays/s {st.get('mrays_per_s')} | status {d.get('status')}")
except Exception as e:
    print(sys.argv[2], sys.argv[3], "FAILED", e)
PY
}
run m1911 draft quick models/samples/m1911.glb --shot hero --size 1800
run m16 draft quick models/m16/m16.glb --shot hero --size 1800
run camera draft quick models/camera_body/camera_body.glb models/camera_lens/camera_lens.glb --shot hero --size 1800
run bust draft quick models/bust_a/bust_a.glb --shot portrait --size 1800
run m1911 standard quick models/samples/m1911.glb --shot hero --size 1800
run camera standard quick models/camera_body/camera_body.glb models/camera_lens/camera_lens.glb --shot hero --size 1800
run bust standard quick models/bust_a/bust_a.glb --shot portrait --size 1800
run m16 standard quick models/m16/m16.glb --shot hero --size 1800
echo "load after: $(loadavg)" | tee -a "$OUT/bench.txt"
