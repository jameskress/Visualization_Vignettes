#!/bin/bash
# Build Ascent 0.9.6 for Shaheen III with GCC 13 (sites/shaheen/README.md,
# "Building Ascent"), with its dependencies as build_ascent.sh pins them:
# Conduit 0.9.9, Viskores 1.2, RAJA, Umpire, Camp, MFEM, HDF5, Silo, ZFP,
# zlib. Release, MPI, OpenMP, 32-bit IDs, our mesh-index and image-times
# patches (--no-patch: neither).
#
#   build-ascent.sh <install dir> [--reuse-deps <install>] [--no-patch] [--jobs N]
#
# --reuse-deps rebuilds only Ascent: the new install links the dependency
# directories of an existing one (build_ascent.sh skips a dependency whose
# install directory exists). Every directory this build makes (ascent-checkout,
# and conduit-v0.9.9 and the rest when they are built here) gets its own
# build-provenance.json, after its objects pass the compiler check. Run on
# login5, which has the limits for long builds:
#   ssh login5 "setsid nohup build-ascent.sh <dir> > <dir>.log 2>&1 &"
set -e
set -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
INSTALL=""
REUSE=""
PATCH=1
JOBS=32
while [ $# -gt 0 ]; do
    case "$1" in
        --reuse-deps) REUSE=$(cd "${2:?--reuse-deps needs a directory}" && pwd); shift 2 ;;
        --no-patch) PATCH=0; shift ;;
        --jobs) JOBS=${2:?}; shift 2 ;;
        -*) echo "unknown option $1" >&2; exit 2 ;;
        *) INSTALL=$1; shift ;;
    esac
done
[ -n "$INSTALL" ] || { sed -n '2,17p' "$0"; exit 2; }
mkdir -p "$INSTALL"
INSTALL=$(cd "$INSTALL" && pwd)
[ -e "$INSTALL/ascent-checkout" ] && { echo "$INSTALL/ascent-checkout exists; not overwriting an install runs may have used." >&2; exit 1; }
export BP_LOG=${BP_LOG:-}

# shellcheck source=/dev/null
source "$HERE/build-provenance.sh"
bp_env_gnu
export CC CXX
CC=$(command -v cc)
CXX=$(command -v CC)

SRC=$INSTALL.src
BUILD=$INSTALL.build
if [ ! -d "$SRC" ]; then
    git clone -q --recursive --shallow-submodules --depth 1 -b v0.9.6 \
        https://github.com/Alpine-DAV/ascent.git "$SRC"
fi
PATCHES=()
for p in "$HERE/patches/ascent-0.9.6-local-mesh-index.patch" \
         "$HERE/patches/ascent-0.9.6-image-times.patch"; do
    # $SRC may be left from an earlier build, with the patches applied.
    if git -C "$SRC" apply --check -R "$p" 2>/dev/null; then
        [ "$PATCH" = 1 ] || bp_die "--no-patch, but $p is applied in $SRC: use another install directory"
    elif [ "$PATCH" = 1 ]; then
        git -C "$SRC" apply "$p" \
            || bp_die "$p neither applies to nor is applied in $SRC"
    fi
    if [ "$PATCH" = 1 ]; then PATCHES+=("$p"); fi
done
# Ascent did not pass the cc and CC wrappers to all of its sub builds, hence
# CC/CXX above and the C++17 and filesystem flags here.
cat > "$SRC/shaheen-host-config.cmake" << 'EOL'
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -std=c++17" CACHE STRING "C++ Compiler Flags" FORCE)
set(CMAKE_EXE_LINKER_FLAGS "${CMAKE_EXE_LINKER_FLAGS} -lstdc++fs" CACHE STRING "Linker Flags" FORCE)
EOL
if [ -n "$REUSE" ]; then
    for d in "$REUSE"/*; do
        b=$(basename "$d")
        [ "$b" = ascent-checkout ] && continue
        [ -d "$d" ] && ln -sfn "$d" "$INSTALL/$b"
    done
fi
CONFIG=(prefix="$BUILD" install_dir="$INSTALL" build_config=Release build_jobs="$JOBS"
        enable_mpi=ON enable_openmp=ON enable_64bit_ids=OFF)
(cd "$SRC" && env "${CONFIG[@]}" ./scripts/build_ascent/build_ascent.sh -H shaheen-host-config.cmake)

# Check, then record, every directory this build made (not the linked ones).
for d in "$INSTALL"/*/; do
    d=${d%/}
    [ -L "$d" ] && continue
    [ -f "$d/build-provenance.json" ] && continue
    b=$(basename "$d")
    bp_check_install "$d"
    if [ "$b" = ascent-checkout ]; then
        bp_write "$d" ascent "$SRC" -- "${CONFIG[@]}" patch="${PATCHES[*]}"
    else
        # build_ascent.sh fetches each dependency's release tarball at the
        # version in its name; its source tree is under the build prefix.
        bp_write "$d" "$b" "" -- "${CONFIG[@]}" "built by build_ascent.sh of $(git -C "$SRC" describe --tags --always)"
    fi
done
echo BUILD_DONE
