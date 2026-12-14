#!/bin/sh
# Build the distributable archives.            sh scripts/package.sh   (or: make package)
#   dist/setpiece-<version>.tar.gz           sources, docs, examples, scenes, tests, licences. No build outputs, no renders,
#                                        no status logs, no .git, no models, no generated caches, nothing over 2 MB.
#   dist/setpiece-showcase-models.tar.gz     models/<name>/: GLBs, manifests, generator scripts, preview images.
# SETPIECE_PKG_SKIP_MODELS=1 skips the (large) second archive.  SETPIECE_PKG_MAX_KB=2048 is the per-file size limit of the first.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
VERSION=$(cat VERSION)
NAME="setpiece-$VERSION"
DIST="$ROOT/dist"
MAX_KB=${SETPIECE_PKG_MAX_KB:-2048}
STAGE=$(mktemp -d "${TMPDIR:-/tmp}/setpiece_pkg.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$DIST" "$STAGE/$NAME"
[ -f "$DIST/.gitignore" ] || printf '*\n' > "$DIST/.gitignore"      # archives are build outputs: never commit them

LIST="$STAGE/files.txt"
SKIPPED="$STAGE/skipped.txt"
: > "$SKIPPED"
# top-level files and source directories that make up the distribution
for f in LICENSE NOTICE.md CHANGELOG.md VERSION Makefile install.sh pyproject.toml .gitignore README.md SKILL.md llms.txt; do [ -f "$f" ] && echo "$f"; done > "$LIST"
for d in core setpiece bin docs examples scenes tests scripts mcp; do
    [ -d "$d" ] || continue
    find "$d" -type f \
        ! -path '*/__pycache__/*' ! -name '*.pyc' ! -name '*.pyo' ! -name '*.o' ! -name '*.a' ! -name '*.so' ! -name '*.dylib' \
        ! -name '*.npy' ! -name '*.npz' ! -name '*.exr' ! -name '*.hdr' ! -name '*.mp4' ! -name '*.gif' ! -name '*.tmp' ! -name '*.log' ! -name '.DS_Store' \
        ! -name 'setpiece_core' ! -name 'setpiece_core.buildinfo.json' ! -path '*.egg-info/*' ! -path '*/out/*' ! -path '*/.git/*' \
        ! -name '*.png.core.json' ! -name '*.result.json' ! -name '*.stats.json'
done >> "$LIST"
sort -u "$LIST" -o "$LIST"

# drop anything large (renders, baked assets): report it instead of shipping it silently
KEEP="$STAGE/keep.txt"
: > "$KEEP"
while IFS= read -r f; do
    kb=$(( ($(wc -c < "$f") + 1023) / 1024 ))
    if [ "$kb" -gt "$MAX_KB" ]; then echo "$kb kB  $f" >> "$SKIPPED"; else echo "$f" >> "$KEEP"; fi
done < "$LIST"

tar -cf - -T "$KEEP" | (cd "$STAGE/$NAME" && tar -xf -)
# manifest (for the clean-room test and for humans)
( cd "$STAGE/$NAME" && find . -type f | sed 's|^\./||' | sort > MANIFEST.txt )
COMMIT=$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "none")
printf 'setpiece %s\npackaged %s\ncommit %s\n' "$VERSION" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$COMMIT" > "$STAGE/$NAME/PACKAGE_INFO.txt"
tar -C "$STAGE" -czf "$DIST/$NAME.tar.gz" "$NAME"

N=$(wc -l < "$STAGE/$NAME/MANIFEST.txt" | tr -d ' ')
SIZE=$(du -k "$DIST/$NAME.tar.gz" | cut -f1)
echo "package: dist/$NAME.tar.gz  $SIZE kB, $N files"
for must in LICENSE VERSION Makefile install.sh pyproject.toml core/Makefile core/main.c core/third_party/LICENSES.md setpiece/cli.py setpiece/mcp_server.py setpiece/doctor.py \
            scripts/build_core.sh docs/INSTALL.md docs/MCP.md mcp/setpiece.mcp.json tests/pkg_cleanroom.sh tests/pkg_sample_model.py; do
    grep -qx "$must" "$STAGE/$NAME/MANIFEST.txt" || { echo "package: ERROR: $must is missing from the archive" >&2; exit 1; }
done
if grep -qE '^(build|out|status|dist|models|\.git)/' "$STAGE/$NAME/MANIFEST.txt"; then
    echo "package: ERROR: excluded directories leaked into the archive" >&2; exit 1
fi
if [ -s "$SKIPPED" ]; then
    echo "package: left out (larger than $MAX_KB kB):"; sed 's/^/    /' "$SKIPPED"
fi

# ---- showcase models
if [ "${SETPIECE_PKG_SKIP_MODELS:-0}" != "1" ] && [ -d models ]; then
    MLIST="$STAGE/models.txt"
    : > "$MLIST"
    for d in models/*/; do
        d=${d%/}
        [ -d "$d" ] || continue
        # the model itself, its manifest, the scripts that generate it, notes and small previews; no caches, no work-in-progress frames
        find "$d" -maxdepth 1 -type f \( -name '*.glb' -o -name 'manifest*.json' -o -name '*.py' -o -name '*.md' -o -name '*.txt' -o -name 'preview_*.png' \) >> "$MLIST"
    done
    sort -u "$MLIST" -o "$MLIST"
    if [ -s "$MLIST" ]; then
        { [ -f LICENSE ] && echo LICENSE; cat "$MLIST"; } > "$STAGE/models_all.txt"
        tar -czf "$DIST/setpiece-showcase-models.tar.gz" -T "$STAGE/models_all.txt"
        MS=$(du -k "$DIST/setpiece-showcase-models.tar.gz" | cut -f1)
        echo "package: dist/setpiece-showcase-models.tar.gz  $((MS / 1024)) MB, $(wc -l < "$MLIST" | tr -d ' ') files, $(grep -c '\.glb$' "$MLIST") GLBs (unpack inside the setpiece-$VERSION directory -> models/)"
    else
        echo "package: no models found under models/: showcase archive not written"
    fi
fi
