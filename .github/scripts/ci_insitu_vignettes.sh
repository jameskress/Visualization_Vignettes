#!/bin/bash
#
# Visualization Vignettes -- in situ vignettes CI job body.
#
# Builds In_Situ_Vignettes (is00, is01, ...) and runs their CTest cases, which
# need only MPI and Conduit: no renderer, no GPU. Conduit is built from its
# release source, C++ only, into build/insitu-ci/conduit, and kept there (the
# workflow caches that folder).
#
# It runs locally exactly as CI runs it (CMake 3.26 or newer, an MPI):
#
#     bash .github/scripts/ci_insitu_vignettes.sh
#
# CONDUIT_PREFIX   a Conduit you already have: used as it is, never changed
# CONDUIT_TARBALL  a source already downloaded (its checksum is checked too)
#
set -euo pipefail

# The version Ascent 0.9.6 brings. To change it, take the new checksum from
# the release page; the workflow's cache key is this file.
CONDUIT_VERSION=0.9.9
CONDUIT_SHA256=53cb6258de9b846ccc5a05205db36e88209fe45c5b786a1f0c0ae63a4302148b

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORK="$REPO_ROOT/build/insitu-ci"
OWN_CONDUIT="$WORK/conduit"
# As in CI: any change to this script (version, options) builds Conduit again.
STAMP=$(sha256sum < "${BASH_SOURCE[0]}")
JOBS="${JOBS:-4}"
# Open MPI counts the runner's cores as slots, fewer than the 8 ranks used. In
# the environment, so the validate scripts' own mpiexec calls get it too.
export OMPI_MCA_rmaps_base_oversubscribe=1

cmake --version | sed -n 1p
mpiexec --version | sed -n 1p

# Only the folder this script made is ever deleted: a CONDUIT_PREFIX is yours.
if [ -n "${CONDUIT_PREFIX:-}" ]; then
    if [ ! -f "$CONDUIT_PREFIX/lib/cmake/conduit/ConduitConfig.cmake" ]; then
        echo "no Conduit in CONDUIT_PREFIX=$CONDUIT_PREFIX" >&2
        exit 1
    fi
elif [ "$(cat "$OWN_CONDUIT/.complete" 2>/dev/null)" != "$STAMP" ]; then
    SRC="$WORK/conduit-src"
    rm -rf "$SRC" "$WORK/conduit-build" "$OWN_CONDUIT"
    mkdir -p "$SRC"
    if [ -z "${CONDUIT_TARBALL:-}" ]; then
        CONDUIT_TARBALL="$WORK/conduit.tar.gz"
        curl --fail --location --silent --show-error --retry 5 --retry-delay 10 \
            -o "$CONDUIT_TARBALL" \
            "https://github.com/LLNL/conduit/releases/download/v$CONDUIT_VERSION/conduit-v$CONDUIT_VERSION-src-with-blt.tar.gz"
    fi
    echo "$CONDUIT_SHA256  $CONDUIT_TARBALL" | sha256sum --check
    tar -xzf "$CONDUIT_TARBALL" -C "$SRC" --strip-components=1
    cmake -S "$SRC/src" -B "$WORK/conduit-build" \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$OWN_CONDUIT" \
        -DBUILD_SHARED_LIBS=ON -DENABLE_MPI=ON -DENABLE_PYTHON=OFF \
        -DENABLE_FORTRAN=OFF -DENABLE_TESTS=OFF -DENABLE_EXAMPLES=OFF \
        -DENABLE_UTILS=OFF -DENABLE_DOCS=OFF
    cmake --build "$WORK/conduit-build" -j "$JOBS"
    cmake --install "$WORK/conduit-build" > /dev/null
    # Written last: an install cut off half way is never taken for a whole one.
    echo "$STAMP" > "$OWN_CONDUIT/.complete"
fi
CONDUIT_PREFIX="${CONDUIT_PREFIX:-$OWN_CONDUIT}"

# A stale build tree would mask a CMake change, so start clean.
rm -rf "$WORK/build"
cmake -S "$REPO_ROOT/In_Situ_Vignettes" -B "$WORK/build" \
    -DConduit_DIR="$CONDUIT_PREFIX/lib/cmake/conduit"
cmake --build "$WORK/build" -j "$JOBS"
ctest --test-dir "$WORK/build" --output-on-failure --no-tests=error

# A check that could not run is not a pass: on Linux every one of them can.
if grep -F '[SKIP]' "$WORK/build/Testing/Temporary/LastTest.log"; then
    echo "the checks above were skipped; none may be on this runner" >&2
    exit 1
fi
