#!/bin/bash
# Build Gray-Scott (gray-scott and analysis-reader) against the Shaheen III
# stack in config.bash, check it, and record its provenance.
#
#   build-gray-scott.sh <build dir name> <install prefix> [extra CMake args...]
#
# The build directory is made under Miniapps/gray-scott (config.bash is run
# from there). Without Ascent there is no analysis-reader: pass
# -DBUILD_ANALYSIS_READER=OFF. Extra arguments override config.bash's, e.g.
#   build-gray-scott.sh build-meshindex /scratch/.../install-meshindex \
#       -DAscent_DIR=.../ascent-0.9.6-gcc13-meshindex-install/ascent-checkout/lib/cmake/ascent
# After installing, the two programs' libraries (ldd) must not mix OpenMP
# runtimes, MPI libraries or compilers (library_provenance.py --strict):
# this check would have refused the CCE-built Ascent on 23 Nov 2026, when
# the sweep's install-meshindex was linked against it. The prefix gets
# build-provenance.json and build-libraries.json (every library, its
# compiler and its build's provenance).
set -e
set -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
GS=$(cd "$HERE/../.." && pwd)
NAME=${1:?usage: build-gray-scott.sh <build dir name> <install prefix> [CMake args]}
PREFIX=${2:?usage: build-gray-scott.sh <build dir name> <install prefix> [CMake args]}
shift 2
case "$NAME" in */*) echo "<build dir name> is a name under $GS, not a path" >&2; exit 2 ;; esac
# config.bash configures $GS_SOURCE_DIR when it is set, but the record
# describes the checkout this script is in.
if [ -n "${GS_SOURCE_DIR:-}" ]; then
    echo "GS_SOURCE_DIR is set ($GS_SOURCE_DIR), but this script builds $GS: unset it, or run that tree's own build-gray-scott.sh" >&2
    exit 2
fi
# The install checks and build-provenance.json go to <install prefix>; an
# extra argument naming CMAKE_INSTALL_PREFIX (the last -D wins), a -U
# pattern that removes it, or --install-prefix would install elsewhere and
# leave an older install there to be recorded. They are refused here, and
# bp_check_prefix checks the prefix CMake recorded after configuring (a -C
# cache script or a project include can set it too). --preset, -B and -S
# would configure another build directory than the one built and checked.
prev=
for a in "$@"; do
    pat=
    case "$a" in -U?*) pat=${a#-U} ;; *) [ "$prev" = -U ] && pat=$a ;; esac
    case "$a" in
        --install-prefix*)
            echo "give the install prefix as <install prefix>, not as $a" >&2; exit 2 ;;
        --preset*|-B*|-S*)
            # The script configures, builds and checks <build dir name>
            # from Miniapps/gray-scott, and nothing else.
            echo "give the build directory as <build dir name>, not as $a" >&2; exit 2 ;;
    esac
    # shellcheck disable=SC2053  # $pat is a glob, as CMake's -U takes it
    if [[ "$a" == *CMAKE_INSTALL_PREFIX* || ( -n "$pat" && CMAKE_INSTALL_PREFIX == $pat ) ]]; then
        echo "give the install prefix as <install prefix>, not as $a" >&2; exit 2
    fi
    prev=$a
done
mkdir -p "$PREFIX"
PREFIX=$(cd "$PREFIX" && pwd)

# shellcheck source=/dev/null
source "$HERE/build-provenance.sh"
# No other build may use the prefix or the build directory until this one has
# written its record.
bp_lock "$PREFIX"
mkdir -p "$GS/$NAME"
bp_lock "$GS/$NAME"
bp_env_gnu
cd "$GS/$NAME"
ARGS=(-DCMAKE_C_COMPILER=cc -DCMAKE_CXX_COMPILER=CC -DCMAKE_INSTALL_PREFIX="$PREFIX" "$@")
bash "$HERE/config.bash" "${ARGS[@]}"
bp_check_prefix "$(pwd)" "$PREFIX"
cmake --build . -j 64
bp_install . "$PREFIX"
bp_check_install "$PREFIX"
# The jobs put ParaView's lib/ on the library path (OSPRay's modules); so
# does this check, so ldd resolves what a run loads.
# The VTK_DIR CMake actually used (the last -D wins, so extra arguments can
# override config.bash's) is inside that ParaView; catalyst_DIR may not be
# (the site's Catalyst has a directory of its own).
VTK_DIR=$(sed -n 's|^VTK_DIR:[A-Z]*=||p' CMakeCache.txt)
[ -n "$VTK_DIR" ] || bp_die "no VTK_DIR in $(pwd)/CMakeCache.txt"
PV_LIB=${VTK_DIR%/lib/cmake/*}/lib
# Both programs, unless CMake was told not to build the reader.
PROGRAMS=("$PREFIX/gray-scott" "$PREFIX/analysis-reader")
if grep -qixE 'BUILD_ANALYSIS_READER:[A-Z]*=(OFF|0|NO|N|FALSE)' CMakeCache.txt; then
    PROGRAMS=("$PREFIX/gray-scott")
fi
LD_LIBRARY_PATH=$PV_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH} \
    bp_library_check "$PREFIX/build-libraries.json" \
        --binaries "${PROGRAMS[@]}" \
        --expect-compiler "gcc-$BP_GCC_MAJOR" --strict \
    || bp_die "the installed programs mix builds (see $PREFIX/build-libraries.json)"
BP_MANIFEST=$(pwd)/install_manifest.txt \
    bp_write "$PREFIX" gray-scott "$GS" -- bash "$HERE/config.bash" "${ARGS[@]}"
echo BUILD_DONE
