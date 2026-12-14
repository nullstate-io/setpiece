#!/bin/sh
# Download the two showcase models that are too large for the main branch (the marble busts, 40-50 MB each).
#   sh scripts/fetch_models.sh            # into models/bust_a/ and models/bust_b/
# They live on the `models` branch of the repository. Override the base address with
#   SETPIECE_MODELS_URL=https://.../raw/models sh scripts/fetch_models.sh
set -e
cd "$(dirname "$0")/.."
BASE=${SETPIECE_MODELS_URL:-https://github.com/nullstate-io/setpiece/raw/models}
get() {  # relative path
    if [ -s "$1" ]; then echo "setpiece: $1 is already present"; return 0; fi
    mkdir -p "$(dirname "$1")"
    echo "setpiece: downloading $BASE/$1"
    if command -v curl >/dev/null 2>&1; then curl -fL --retry 2 -o "$1.part" "$BASE/$1"
    elif command -v wget >/dev/null 2>&1; then wget -O "$1.part" "$BASE/$1"
    else echo "setpiece: need curl or wget" >&2; exit 1; fi
    mv "$1.part" "$1"
}
get models/bust_a/bust_a.glb
get models/bust_b/bust_b.glb
ls -l models/bust_a/bust_a.glb models/bust_b/bust_b.glb
echo "setpiece: done. Try: python3 -m setpiece render scenes/bust/hero.json --quality draft"
