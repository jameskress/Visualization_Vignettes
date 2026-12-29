#!/bin/bash
#
# Visualization Vignettes -- in situ vignettes CI job body.
#
# Builds In_Situ_Vignettes (is00, is01, ...) and runs their CTest cases, which
# need only MPI and Conduit: no renderer, no GPU. Conduit is built from its
# release source, C++ only, into CONDUIT_PREFIX; if one is already there (the
# workflow caches it) it is used as it is.
#
# It runs locally exactly as CI runs it (CMake 3.26 or newer, an MPI):
#
#     bash .github/scripts/ci_insitu_vignettes.sh
#
# CONDUIT_PREFIX   where Conduit is or goes  (default: build/insitu-ci/conduit)
# CONDUIT_TARBALL  a source already downloaded (its checksum is checked too)
#
set -euo pipefail

# The version Ascent 0.9.6 brings. To change it, take the new checksum from
# the release page; the workflow's cache key is this file.
CONDUIT_VERSION=0.9.9
CONDUIT_SHA256=53cb6258de9b846ccc5a05205db36e88209fe45c5b786a1f0c0ae63a4302148b

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORK="$REPO_ROOT/build/insitu-ci"
CONDUIT_PREFIX="${CONDUIT_PREFIX:-$WORK/conduit}"
JOBS="${JOBS:-4}"
# Open MPI counts the runner's cores as slots, fewer than the 8 ranks used. In
# the environment, so the validate scripts' own mpiexec calls get it too.
export OMPI_MCA_rmaps_base_oversubscribe=1

cmake --version | head -1
mpiexec --version | head -1

if [ ! -f "$CONDUIT_PREFIX/.complete" ]; then
    SRC="$WORK/conduit-src"
    rm -rf "$SRC" "$WORK/conduit-build" "$CONDUIT_PREFIX"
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
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$CONDUIT_PREFIX" \
        -DBUILD_SHARED_LIBS=ON -DENABLE_MPI=ON -DENABLE_PYTHON=OFF \
        -DENABLE_FORTRAN=OFF -DENABLE_TESTS=OFF -DENABLE_EXAMPLES=OFF \
        -DENABLE_UTILS=OFF -DENABLE_DOCS=OFF
    cmake --build "$WORK/conduit-build" -j "$JOBS"
    cmake --install "$WORK/conduit-build" > /dev/null
    # Written last: an install cut off half way is never taken for a whole one.
    touch "$CONDUIT_PREFIX/.complete"
fi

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
