#!/bin/sh
# Compile tests/bsdf_tests.c against core/bsdf.c (no other core module needed) and run it. Exit code 0 = pass.
set -e
cd "$(dirname "$0")/.."
mkdir -p build/bsdf
${CC:-gcc} -O2 -march=native -ffast-math -fno-finite-math-only -std=gnu11 -Wall -Wextra -Wno-unused-parameter -Wno-unused-function \
    tests/bsdf_tests.c core/bsdf.c -lm -o build/bsdf/bsdf_tests
exec nice build/bsdf/bsdf_tests "$@"
