#!/bin/sh
# Download the two showcase models that are too large for the git repository (the marble busts, 40-50 MB each).
#   sh scripts/fetch_models.sh            # into models/bust_a/ and models/bust_b/
# They are attached to the GitHub release as setpiece-showcase-busts.tar.gz. Override the address with
#   SETPIECE_MODELS_URL=https://.../setpiece-showcase-busts.tar.gz sh scripts/fetch_models.sh
set -e
cd "$(dirname "$0")/.."
VERSION=$(cat VERSION 2>/dev/null || echo 0.2.0)
URL=${SETPIECE_MODELS_URL:-https://github.com/nullstate-io/setpiece/releases/download/v$VERSION/setpiece-showcase-busts.tar.gz}
if [ -f models/bust_a/bust_a.glb ] && [ -f models/bust_b/bust_b.glb ]; then
    echo "setpiece: both bust models are already present"; exit 0
fi
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
echo "setpiece: downloading $URL"
if command -v curl >/dev/null 2>&1; then curl -fL --retry 2 -o "$TMP/busts.tar.gz" "$URL"
elif command -v wget >/dev/null 2>&1; then wget -O "$TMP/busts.tar.gz" "$URL"
else echo "setpiece: need curl or wget" >&2; exit 1; fi
tar xzf "$TMP/busts.tar.gz"          # holds models/bust_a/bust_a.glb and models/bust_b/bust_b.glb
ls -l models/bust_a/bust_a.glb models/bust_b/bust_b.glb
echo "setpiece: done. Try: python3 -m setpiece render scenes/bust/hero.json --quality draft"
