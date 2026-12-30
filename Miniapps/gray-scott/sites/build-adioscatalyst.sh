#!/bin/bash
# Build Kitware's AdiosCatalyst for the Catalyst writer's
# "catalyst_implementation": "adios" (#224), on any site.
#
#   catalyst_DIR=<catalyst 2.1>/lib/cmake/catalyst-2.1 \
#   ADIOS2_DIR=<adios2>/lib/cmake/adios2 \
#       build-adioscatalyst.sh <source dir> <install prefix> [CMake args...]
#
# The catalyst/2.1.0 and adios2/2.13.0 modules of the Shaheen stack set both
# variables. The source is cloned at $ADIOSCATALYST_TAG (default v0.2) when
# <source dir> does not exist; one that exists must be a clean checkout of
# that tag, so the install is what its name says. The build is in a new
# directory beside the source.
#
# AdiosCatalyst v0.2 needs Catalyst 2.1. The Catalyst 2.0 inside a ParaView
# 6.2.1 superbuild is refused here, before anything is built.
set -e -o pipefail
USAGE="usage: build-adioscatalyst.sh <source dir> <install prefix> [CMake args...]"
SRC=${1:?$USAGE}
PREFIX=${2:?$USAGE}
shift 2
TAG=${ADIOSCATALYST_TAG:-v0.2}
URL=https://gitlab.kitware.com/paraview/adioscatalyst.git
die() { echo "build-adioscatalyst.sh: $*" >&2; exit 1; }

[ -n "${catalyst_DIR:-}" ] || die "set catalyst_DIR (Catalyst 2.1's lib/cmake/catalyst-2.1)"
[ -n "${ADIOS2_DIR:-}" ] || die "set ADIOS2_DIR (ADIOS2's lib/cmake/adios2)"
[ -f "$catalyst_DIR/catalyst-config.cmake" ] || die "no catalyst-config.cmake in $catalyst_DIR"
[ -f "$ADIOS2_DIR/adios2-config.cmake" ] || die "no adios2-config.cmake in $ADIOS2_DIR"
CAT_VERSION=$(sed -n 's/^set(PACKAGE_VERSION "\([0-9.]*\)".*/\1/p' "$catalyst_DIR/catalyst-config-version.cmake" | head -n 1)
[ -n "$CAT_VERSION" ] || die "cannot read Catalyst's version in $catalyst_DIR"
[ "$(printf '2.1\n%s\n' "$CAT_VERSION" | sort -V | head -n 1)" = 2.1 ] \
    || die "Catalyst $CAT_VERSION in $catalyst_DIR: AdiosCatalyst needs 2.1 or newer"

[ -e "$SRC" ] || git clone --quiet --branch "$TAG" --depth 1 "$URL" "$SRC"
SRC=$(cd "$SRC" && pwd)
WANT=$(git -C "$SRC" rev-parse --verify --quiet "refs/tags/$TAG^{commit}") || die "$SRC has no tag $TAG"
[ "$(git -C "$SRC" rev-parse HEAD)" = "$WANT" ] || die "$SRC is not at $TAG"
[ -z "$(git -C "$SRC" status --porcelain --untracked-files=no)" ] || die "$SRC has local changes"
mkdir -p "$PREFIX"
PREFIX=$(cd "$PREFIX" && pwd)

BUILD=$(mktemp -d "$SRC-build.XXXXXX")
# Run paths to Catalyst and ADIOS2 stay in the install, so both programs load
# the libraries they were built with. lib, not lib64, on every site: settings
# and tests name <prefix>/lib/catalyst.
# The caller's arguments come before the paths checked above, so those win and
# the build record is right.
cmake -S "$SRC" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release "$@" -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_INSTALL_RPATH_USE_LINK_PATH=ON \
    -Dcatalyst_DIR="$catalyst_DIR" -DADIOS2_DIR="$ADIOS2_DIR"
cmake --build "$BUILD" -j "${JOBS:-16}"
cmake --install "$BUILD"
LIB=$PREFIX/lib/catalyst/libcatalyst-adios.so
if [ ! -f "$LIB" ] || [ ! -x "$PREFIX/bin/AdiosReplay" ]; then
    die "the install in $PREFIX is not complete"
fi
for f in "$LIB" "$PREFIX/bin/AdiosReplay"; do
    LIBS=$(ldd "$f") || die "ldd cannot read $f"
    if grep "not found" <<< "$LIBS"; then die "$f does not find its libraries"; fi
done
# AdiosCatalyst has no version of its own: record what this install is.
printf 'adioscatalyst %s %s\ncatalyst %s %s\nadios2 %s\n' "$TAG" "$WANT" \
    "$CAT_VERSION" "$catalyst_DIR" "$ADIOS2_DIR" > "$PREFIX/adioscatalyst-build.txt"
rm -rf "$BUILD"
echo "catalyst_lib_path: $(dirname "$LIB")"
echo "AdiosReplay:       $PREFIX/bin/AdiosReplay"
echo BUILD_DONE
