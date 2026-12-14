#!/bin/bash
# usage: build.sh [glb] [previews] [section]
cd "$(dirname "$0")"
S="node ${SCULTA:-node_modules/sculta-3d/bin/sculta.mjs}"   # npm install sculta-3d, or set $SCULTA
for what in "$@"; do
  case $what in
    glb) python3 gen_lens.py && nice $S eval --scene --critique --out camera_lens.glb camera_lens.sculta > crit.txt 2>&1; grep -E "^(ERR|OK)" crit.txt | cut -c1-300
         nice $S eval --scene --critique --out camera_lens_caps.glb camera_lens_caps.sculta > crit_caps.txt 2>&1; grep -E "^(ERR|OK)" crit_caps.txt | cut -c1-300 ;;
    previews) python3 gen_lens.py --preview --nohood >/dev/null
         for v in front right top back; do nice $S render --scene --view $v --size 1400 --out preview_$v.png _preview_nohood.sculta 2>&1 | grep ERR; done
         mv preview_right.png preview_side.png
         python3 gen_lens.py --preview >/dev/null
         nice $S render --scene --view iso --size 1400 --out preview_iso.png _preview.sculta 2>&1 | grep ERR
         nice $S render --scene --view quad --size 1400 --out preview_caps.png _preview_caps.sculta 2>&1 | grep ERR ;;
    section) python3 gen_lens.py --section >/dev/null
         nice $S render --scene --view right --size 1600 --out preview_section.png camera_lens_section.sculta 2>&1 | grep ERR ;;
  esac
done
