#!/bin/bash
#
# Visualization Vignettes -- In Situ Vignettes
#
# is01_ghostCorrectness -- local developer run. Extra arguments go to the
# vignette (--global=L, --iso=V, --image=NAME, --fault=origin|mask|halo).
#
set -euo pipefail

BUILD_DIR="${BUILD_DIR:-$(cd "$(dirname "$0")/../.." && pwd)/build-insitu}"
RANKS="${RANKS:-3}"

BIN="$BUILD_DIR/is01_ghostCorrectness/is01_ghostCorrectness"

if [ ! -x "$BIN" ]; then
  echo "error: $BIN not found. Configure and build first:" >&2
  echo "  cmake -S In_Situ_Vignettes -B $BUILD_DIR -DConduit_DIR=..." >&2
  echo "  cmake --build $BUILD_DIR -j" >&2
  exit 1
fi

echo "Running is01_ghostCorrectness on $RANKS rank(s)"
mpiexec -n "$RANKS" "$BIN" "$@"
