#!/bin/bash
# #182 Gray-Scott, workstation, Ascent vignette build (and the analysis
# reader): Ascent 0.9.6 with the mesh-index patch and its own Viskores 1.2.0,
# ADIOS2 52de5a205-noarena, and the deps' minimal VTK with Viskores off, so the one
# Viskores in the process is Ascent's (Ibex's layout). No ParaView: its Viskores
# and its ADIOS2 would be second copies.
#
#   build-gs-ascent.sh <deps dir> <install prefix> [--jobs N]
#
# Builds in <this checkout>/Miniapps/gray-scott/build-gs-ascent. Then: source
# MODULES-ascent.sh.
set -e -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
GS=$(cd "$HERE/../.." && pwd)
D=$(cd "${1:?usage: build-gs-ascent.sh <deps dir> <install prefix> [--jobs N]}" && pwd)
P=${2:?usage: build-gs-ascent.sh <deps dir> <install prefix> [--jobs N]}
# Absolute before the cd below, or a relative prefix lands in the build directory.
mkdir -p "$P" && P=$(cd "$P" && pwd)
JOBS=32
[ "${3:-}" = --jobs ] && JOBS=${4:?}
# A missing directory makes find fail; under pipefail that would end the
# script here, before the guards below can say which dependency is missing.
V=$({ find "$D/vtk-pv621-noviskores" -path "*/cmake/vtk-*/vtk-config.cmake" -printf "%h\n" 2>/dev/null || true; } | head -1)
A=$({ find "$D/adios2-52de5a205-noarena" -maxdepth 3 -path "*/cmake/adios2" -type d 2>/dev/null || true; } | head -1)
ASC=$D/ascent-0.9.6-meshindex/ascent-checkout/lib/cmake/ascent
[ -f "$ASC/AscentConfig.cmake" ] || { echo "no Ascent in $D (run build-gs-deps.sh)" >&2; exit 1; }
[ -n "$A" ] || { echo "no ADIOS2 in $D (run build-gs-deps.sh)" >&2; exit 1; }
[ -n "$V" ] || { echo "no Viskores-off VTK in $D (run build-gs-deps.sh)" >&2; exit 1; }
mkdir -p "$GS/build-gs-ascent" && cd "$GS/build-gs-ascent"
cmake -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_INSTALL_PREFIX="$P" \
  -DCMAKE_BUILD_TYPE=Release -DENABLE_TIMERS=ON -DENABLE_ASCENT=ON -DENABLE_CATALYST=OFF \
  -DENABLE_ADIOS2=ON -DENABLE_KOMBYNELITE=OFF -DBUILD_ANALYSIS_READER=ON \
  -DVTK_DIR="$V" -DAscent_DIR="$ASC" -DADIOS2_DIR="$A" "$GS"
cmake --build . -j "$JOBS"
cmake --install .
echo BUILD_DONE
