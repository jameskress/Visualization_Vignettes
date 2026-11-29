#!/bin/bash
# Build ParaView 6.2.1 (Catalyst 2.0) with the superbuild for Shaheen III,
# GCC 13 and cray-mpich (sites/shaheen/README.md, "Stack" and "ParaView").
# Viskores and VTK-m stay off: Ascent 0.9.6 brings its own Viskores (32-bit
# IDs), and two in one process share symbols (17 Nov 2026).
#
#   build-paraview.sh <paraview-superbuild checkout> <build dir> [--jobs N]
#
# Installs to <build dir>/install, which gets the build-provenance.json once
# its objects pass the compiler check. Run on login5 (a superbuild died on
# login2): ssh login5 "setsid nohup build-paraview.sh ... > build.log 2>&1 &"
set -e
set -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SRC=${1:?usage: build-paraview.sh <superbuild checkout> <build dir> [--jobs N]}
B=${2:?usage: build-paraview.sh <superbuild checkout> <build dir> [--jobs N]}
JOBS=64
[ "${3:-}" = --jobs ] && JOBS=${4:?}
SRC=$(cd "$SRC" && pwd)
[ -e "$B/install" ] && { echo "$B/install exists; not overwriting an install runs may have used." >&2; exit 1; }
mkdir -p "$B"
B=$(cd "$B" && pwd)
echo "host: $(hostname)  start: $(date -u +%FT%TZ)"

# shellcheck source=/dev/null
source "$HERE/build-provenance.sh"
bp_env_gnu
CONFIG=(-DCMAKE_C_COMPILER=cc -DCMAKE_CXX_COMPILER=CC
  -DCMAKE_BUILD_TYPE=RelWithDebInfo -Dparaview_SOURCE_SELECTION=6.2.1
  -DPARAVIEW_BUILD_EDITION=CANONICAL
  -DENABLE_paraview=ON -DENABLE_catalyst=ON -DENABLE_mpi=ON -DUSE_SYSTEM_mpi=ON
  -DENABLE_python3=ON -DENABLE_ospray=ON -DENABLE_osmesa=ON -DENABLE_openmp=ON
  -DENABLE_hdf5=ON -DENABLE_netcdf=ON -DENABLE_nlohmannjson=ON -DENABLE_cxx11=ON
  -DENABLE_viskores=OFF -DENABLE_vtkm=OFF
  -Dsuperbuild_download_location="$B/downloads")
cmake -S "$SRC" -B "$B" "${CONFIG[@]}"
nice -n 10 cmake --build "$B" -j "$JOBS"
if [ -n "$(find "$B/install/lib" -maxdepth 1 \( -iname '*viskores*' -o -iname '*vtkm*' \) -print -quit)" ]; then
    bp_die "Viskores or VTK-m in $B/install/lib; it would collide with Ascent's"
fi
# The superbuild installs ISPC and uv as their projects built them (GCC 7
# and 10; libispcrt needs LLVM's libomp): noted, not refused.
bp_check_install "$B/install" '/(bin/ispc|bin/uv|lib/libispcrt[^/]*)$'
bp_write "$B/install" paraview "$SRC" -- cmake "${CONFIG[@]}"
echo BUILD_DONE
