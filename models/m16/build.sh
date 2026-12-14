#!/bin/bash
# Full build: generate DSL, export GLB (strict), write manifest. Usage: build.sh [previews]
cd models/m16
S="node ${SCULTA:-node_modules/sculta-3d/bin/sculta.mjs}"   # npm install sculta-3d, or set $SCULTA
python3 gen_m16.py || exit 1
nice $S eval --scene --critique --out m16_new.glb m16.sculta 2>&1 | grep -v PART_INTERS | cut -c1-240 | grep -E "^OK|^ERR|WARN|WT=[^o]" | head -20
[ -f m16_new.glb ] && mv m16_new.glb m16.glb
python3 make_manifest.py
