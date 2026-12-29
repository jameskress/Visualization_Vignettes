#!/bin/bash
# Build this checkout's Gray-Scott with Ascent, and the analysis reader, on
# Ibex, for the in situ vignettes (README.md, "Vignette build"):
#
#   build-gs-ascent.sh <install prefix>
#
# Ascent 0.9.6 + mesh-index patch with its own Viskores 1.2.0 (32-bit IDs),
# ADIOS2 52de5a205-noarena, and a minimal VTK with Viskores off
# (deps/vtk-pv621-noviskores). No ParaView module in the environment: since
# 2026.12 the site ParaView has Viskores on, and its VTK config defines the
# viskores:: targets Ascent's config then cannot complete. The install gets
# MODULES-ascent.sh as its MODULES.sh.
set -e -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
GS=$(cd "$HERE/../.." && pwd)
D=/ibex/user/kressjm/vv-gs-builds/deps
P=${1:?usage: build-gs-ascent.sh <install prefix>}
if [ -n "$(ls -A "$P" 2>/dev/null)" ]; then
  echo "$P is not empty; not overwriting an install runs may have used." \
       "Name a new one, or remove it if a build failed there." >&2
  exit 1
fi
module purge
# As in MODULES-ascent.sh: the tree that has these modules.
module use /sw/rl9g/modulefiles/compilers /sw/rl9g/modulefiles/libs
module load openmpi/4.1.4/gnu11.2.1-cuda11.8
module load gcc/13.2.0
module load cmake/3.28.4/gnu-11.3.1
module list 2>&1
# A module that fails can still return 0.
GCC=$(gcc -dumpversion)
if [ "${GCC%%.*}" != 13 ]; then
  echo "gcc is version $GCC, not 13: the modules above did not load" >&2
  exit 1
fi
VTKDIR=$(find "$D/vtk-pv621-noviskores" -path "*/cmake/vtk-*/vtk-config.cmake" -printf "%h\n" | head -1)
mkdir -p "$P"
P=$(cd "$P" && pwd)
# --fresh: keep nothing an earlier build found.
cmake --fresh -S "$GS" -B "$P.build" \
  -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_INSTALL_PREFIX="$P" \
  -DCMAKE_BUILD_TYPE=Release -DENABLE_TIMERS=ON -DENABLE_ASCENT=ON -DENABLE_CATALYST=OFF \
  -DENABLE_ADIOS2=ON -DENABLE_KOMBYNELITE=OFF -DBUILD_ANALYSIS_READER=ON \
  -DVTK_DIR="$VTKDIR" \
  -DAscent_DIR=$D/ascent-0.9.6-gcc13-meshindex/ascent-checkout/lib/cmake/ascent \
  -DADIOS2_DIR=$D/adios2-52de5a205-noarena-gcc13/lib64/cmake/adios2 \
  -DCMAKE_EXE_LINKER_FLAGS="-Wl,-rpath,/sw/rl9g/gcc/13.2.0/rl9_binary/lib64" \
  -DFETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON=$D/nlohmann_json-v3.11.3
cmake --build "$P.build" -j 24
cmake --install "$P.build"
cp "$HERE/MODULES-ascent.sh" "$P/MODULES.sh"
echo "BUILD_DONE: GS_BIN_ASCENT=$P/gray-scott"
