#!/bin/sh
# Build the harness bundles: the plugin under test + React 18 from any node_modules that has it.
#   CANVAS_NODE_MODULES=/path/to/node_modules ./build.sh [OUT_DIR] [plugin names...]
# Defaults to the hermes-canvas build tree (react 18.3.1 + esbuild) and both canvas plugins.
# The output folder is then served statically (e.g. `python3 -m http.server`) and harness.html
# is opened with ?plugin=<name>. Nothing here touches the live Webapp or any board.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
NM=${CANVAS_NODE_MODULES:-$HOME/.hermes/canvas/build/node_modules}
OUT=${1:-$HOME/.hermes/cache/scratch/canvas-plugin-harness}
shift 2>/dev/null || true
mkdir -p "$OUT"
for name in "$@"; do
  src=${HERMES_HOME:-$HOME/.hermes}/plugins/$name/desktop/plugin.js
  [ -f "$src" ] || { echo "skip $name (no $src)"; continue; }
  NODE_PATH="$NM" "$NM/.bin/esbuild" "$HERE/test-entry.js" --bundle --format=esm \
    --external:@hermes/plugin-sdk --define:process.env.NODE_ENV='"development"' \
    --alias:@test/plugin="$src" --outfile="$OUT/$name.bundle.js" --log-level=warning
  echo "built $name <- $src"
done
cp "$HERE/sdk-stub.js" "$HERE/harness.html" "$OUT/"
echo "$OUT"
