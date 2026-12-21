#!/bin/sh
# Build the harness bundles: the plugin under test + React 18 from any node_modules that has it.
#   CANVAS_NODE_MODULES=/path/to/node_modules ./build.sh [OUT_DIR] [plugin names...]
# Defaults: this package's desktop/plugin.js (in the muses profile's plugins dir) and the muses
# board's OWN build tree, <root>/profiles/muses/canvas/build/node_modules (react 18.3.1 + esbuild,
# `npm ci --prefer-offline --ignore-scripts` there once). A name not found there is looked up in
# the launch home's plugins (e.g. hermes-canvas). The output folder is then served statically
# (e.g. `python3 -m http.server`) and harness.html is opened with ?plugin=<name>.
# Nothing here touches the live Webapp or any board.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
PROFILE_HOME=${HERMES_HOME:-$HOME/.hermes/profiles/muses}
NM=${CANVAS_NODE_MODULES:-$PROFILE_HOME/canvas/build/node_modules}
OUT=${1:-$PROFILE_HOME/cache/scratch/canvas-plugin-harness}
shift 2>/dev/null || true
[ $# -gt 0 ] || set -- muses-canvas
mkdir -p "$OUT"
for name in "$@"; do
  src=$PROFILE_HOME/plugins/$name/desktop/plugin.js
  [ -f "$src" ] || src=${HERMES_HOME:-$HOME/.hermes}/plugins/$name/desktop/plugin.js
  [ -f "$src" ] || { echo "skip $name (no desktop/plugin.js in $PROFILE_HOME/plugins or the launch home)"; continue; }
  NODE_PATH="$NM" "$NM/.bin/esbuild" "$HERE/test-entry.js" --bundle --format=esm \
    --external:@hermes/plugin-sdk --define:process.env.NODE_ENV='"development"' \
    --alias:@test/plugin="$src" --outfile="$OUT/$name.bundle.js" --log-level=warning
  echo "built $name <- $src"
done
cp "$HERE/sdk-stub.js" "$HERE/harness.html" "$OUT/"
echo "$OUT"
