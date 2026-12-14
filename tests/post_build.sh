#!/bin/sh
# Builds a private core and the denoiser test tool. Usage: sh tests/post_build.sh
set -e
cd "$(dirname "$0")/.."
make -s -C core B=../build/post
OBJS=$(ls build/post/obj/*.o build/post/obj/third_party/*.o | grep -v '/main.o')
cc -O2 -std=gnu11 -pthread -o build/post/post_denoise_cli tests/post_denoise_cli.c $OBJS -lm
echo built build/post/setpiece_core build/post/post_denoise_cli
