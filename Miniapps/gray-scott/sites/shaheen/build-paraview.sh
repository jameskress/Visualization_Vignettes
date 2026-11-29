#!/bin/bash
# Build ParaView 6.2.1 (Catalyst 2.0) with the superbuild for Shaheen III,
# GCC 13 and cray-mpich (sites/shaheen/README.md, "Stack" and "ParaView").
# Viskores and VTK-m stay off: Ascent 0.9.6 brings its own Viskores (32-bit
# IDs), and two in one process share symbols (17 Nov 2026).
#
#   build-paraview.sh <paraview-superbuild checkout> <build dir> [--jobs N]
#                     [--paraview-source <ParaView source tree>]
#
# Installs to <build dir>/install, which gets the build-provenance.json once
# its objects pass the compiler check. Run on login5 (a superbuild died on
# login2): ssh login5 "setsid nohup build-paraview.sh ... > build.log 2>&1 &"
#
# --paraview-source builds ParaView from that tree (the 6.2.1 release with
# our patches applied, README "ParaView") instead of the release tarball:
# paraview_SOURCE_SELECTION=source, recorded in build-provenance.json with
# everything else. The tree must be 6.2.1 (version.txt) and have a
# PATCH_PROVENANCE.txt (the patch and patched-file hashes, written by the
# README recipe) in it or its parent, or the build does not start; that file
# is copied into <install>/PARAVIEW_SOURCE.txt before build-provenance.json
# is written. build-provenance.json's "source" describes the superbuild
# checkout; the patched tree's path is in its configure arguments.
set -e
set -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
USAGE="usage: build-paraview.sh <superbuild checkout> <build dir> [--jobs N] [--paraview-source DIR]"
SRC=${1:?$USAGE}
B=${2:?$USAGE}
shift 2
JOBS=64
PVSRC=
while [ $# -gt 0 ]; do
    case "$1" in
        --jobs) JOBS=${2:?$USAGE}; shift 2 ;;
        --paraview-source) PVSRC=${2:?$USAGE}; shift 2 ;;
        *) echo "$USAGE" >&2; exit 2 ;;
    esac
done
SRC=$(cd "$SRC" && pwd)
SELECTION=(-Dparaview_SOURCE_SELECTION=6.2.1)
if [ -n "$PVSRC" ]; then
    PVSRC=$(cd "$PVSRC" && pwd)
    [ "$(cat "$PVSRC/version.txt" 2>/dev/null)" = 6.2.1 ] \
        || { echo "$PVSRC: version.txt is not 6.2.1" >&2; exit 1; }
    PATCHPROV=
    for f in "$PVSRC/PATCH_PROVENANCE.txt" "$PVSRC/../PATCH_PROVENANCE.txt"; do
        [ -f "$f" ] && { PATCHPROV=$(readlink -f "$f"); break; }
    done
    [ -n "$PATCHPROV" ] || { echo "$PVSRC: no PATCH_PROVENANCE.txt in it or its parent (README recipe)" >&2; exit 1; }
    SELECTION=(-Dparaview_SOURCE_SELECTION=source -Dparaview_SOURCE_DIR="$PVSRC")
fi
[ -e "$B/install" ] && { echo "$B/install exists; not overwriting an install runs may have used." >&2; exit 1; }
mkdir -p "$B"
B=$(cd "$B" && pwd)
echo "host: $(hostname)  start: $(date -u +%FT%TZ)"

# shellcheck source=/dev/null
source "$HERE/build-provenance.sh"
bp_env_gnu
CONFIG=(-DCMAKE_C_COMPILER=cc -DCMAKE_CXX_COMPILER=CC
  -DCMAKE_BUILD_TYPE=RelWithDebInfo "${SELECTION[@]}"
  -DPARAVIEW_BUILD_EDITION=CANONICAL
  -DENABLE_paraview=ON -DENABLE_catalyst=ON -DENABLE_mpi=ON -DUSE_SYSTEM_mpi=ON
  -DENABLE_python3=ON -DENABLE_ospray=ON -DENABLE_osmesa=ON -DENABLE_openmp=ON
  -DENABLE_hdf5=ON -DENABLE_netcdf=ON -DENABLE_nlohmannjson=ON -DENABLE_cxx11=ON
  -DENABLE_viskores=OFF -DENABLE_vtkm=OFF
  -Dsuperbuild_download_location="$B/downloads")
cmake -S "$SRC" -B "$B" "${CONFIG[@]}"
nice -n 10 cmake --build "$B" -j "$JOBS"
# Viskores and VTK-m libraries by their own names; '*vtkm*' alone also
# matched ParaView's libvtkmetaio and stopped every 6.2.1 build (29 Nov 2026).
if [ -n "$(find "$B/install/lib" -maxdepth 1 \( -iname '*viskores*' -o -iname 'libvtkm_*' \
    -o -iname 'libvtkm-*' -o -iname 'libvtkmdiy*' -o -iname 'libvtkvtkm*' \
    -o -iname '*AcceleratorsVTKm*' \) -print -quit)" ]; then
    bp_die "Viskores or VTK-m in $B/install/lib; it would collide with Ascent's"
fi
# The superbuild installs ISPC and uv as their projects built them (GCC 7
# and 10; libispcrt needs LLVM's libomp): noted, not refused.
bp_check_install "$B/install" '/(bin/ispc|bin/uv|lib/libispcrt[^/]*)$'
# the source record first: an install with build-provenance.json is complete
if [ -n "$PVSRC" ]; then
    {
        echo "ParaView source: $PVSRC (paraview_SOURCE_SELECTION=source)"
        echo "--- $PATCHPROV"
        cat "$PATCHPROV"
    } > "$B/install/PARAVIEW_SOURCE.txt"
fi
bp_write "$B/install" paraview "$SRC" -- cmake "${CONFIG[@]}"
echo BUILD_DONE
