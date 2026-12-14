#!/bin/sh
# Denoise the saved 4/8/16 spp test AOVs with the built-in denoiser and print metrics against the 256 spp reference.
# Usage: sh tests/post_dn_eval.sh [mode]      (needs out/post_m{4,8,16,256}.json + AOVs, see docs/POST.md "Evaluation")
cd "$(dirname "$0")/.."; A=out/post_aov; M=${1:-auto}
for s in 4 8 16; do build/post/post_denoise_cli out/post_m$s.json $M > /dev/null 2>&1; done
R=$A/m256.beauty.npy; [ -f $A/m256.beauty_dn.npy ] && R=$A/m256.beauty_dn.npy   # prefer the OIDN-cleaned reference when present
python3 tests/post_psnr.py $R $A/m4.beauty_cdn.npy $A/m8.beauty_cdn.npy $A/m16.beauty_cdn.npy $A/m256.beauty_cdn.npy
