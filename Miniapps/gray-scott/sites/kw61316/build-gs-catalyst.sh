#!/bin/bash
# #182 Gray-Scott, workstation, Catalyst vignette build against the
# ParaView 6.2.1 superbuild from build-gs-deps.sh (Viskores on, like the site
# modules). Linked against the ADIOS2 that ParaView ships, 2.12.1 here, so one
# ADIOS2 per process (#247), as on Shaheen and Ibex. No Ascent: its Viskores would clash
# with ParaView's.
#
#   build-gs-catalyst.sh <deps dir> <install prefix> [--jobs N]
#
# Builds in <this checkout>/Miniapps/gray-scott/build-gs-catalyst, so the binary is
# from the checkout the suite runs. Then: source MODULES-catalyst.sh.
set -e -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
GS=$(cd "$HERE/../.." && pwd)
D=$(cd "${1:?usage: build-gs-catalyst.sh <deps dir> <install prefix> [--jobs N]}" && pwd)
P=${2:?usage: build-gs-catalyst.sh <deps dir> <install prefix> [--jobs N]}
# Absolute before the cd below, or a relative prefix lands in the build directory.
mkdir -p "$P" && P=$(cd "$P" && pwd)
JOBS=32
[ "${3:-}" = --jobs ] && JOBS=${4:?}
R=$D/paraview-6.2.1/install
A=$R/lib/cmake/adios2
[ -f "$R/lib/cmake/catalyst-2.0/catalyst-config.cmake" ] || { echo "no ParaView 6.2.1 in $D (run build-gs-deps.sh)" >&2; exit 1; }
[ -d "$A" ] || { echo "the ParaView in $D ships no ADIOS2 (paraview-6.2.cmake sets ENABLE_adios2)" >&2; exit 1; }
mkdir -p "$GS/build-gs-catalyst" && cd "$GS/build-gs-catalyst"
cmake -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_INSTALL_PREFIX="$P" \
  -DCMAKE_BUILD_TYPE=Release -DENABLE_TIMERS=ON -DENABLE_ASCENT=OFF -DENABLE_CATALYST=ON \
  -DENABLE_ADIOS2=ON -DENABLE_KOMBYNELITE=OFF -DBUILD_ANALYSIS_READER=OFF \
  -Dcatalyst_DIR="$R/lib/cmake/catalyst-2.0" -DVTK_DIR="$R/lib/cmake/paraview-6.2/vtk" \
  -DADIOS2_DIR="$A" "$GS"
cmake --build . -j "$JOBS"
cmake --install .
echo BUILD_DONE
