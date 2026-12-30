#!/bin/bash
# Build this checkout's Gray-Scott with Catalyst on Ibex, for the in situ
# vignettes (README.md, "Vignette build"). A few minutes on a login node:
#
#   build-gs-catalyst.sh <install prefix>
#
# It links the site ParaView 6.2.1 named in MODULES-catalyst.sh, that build's
# Catalyst library, and the one ADIOS2 ParaView itself uses (two in a process
# corrupt the heap at exit, #247). The compiler is the system's GCC 11, as
# theirs was. No Ascent: its Viskores would clash with ParaView's. The install
# gets MODULES-catalyst.sh as its MODULES.sh.
set -e -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
GS=$(cd "$HERE/../.." && pwd)
P=${1:?usage: build-gs-catalyst.sh <install prefix>}
if [ -n "$(ls -A "$P" 2>/dev/null)" ]; then
  echo "$P is not empty; not overwriting an install runs may have used." \
       "Name a new one, or remove it if a build failed there." >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$HERE/MODULES-catalyst.sh"
module load cmake/3.28.4/gnu-11.3.1
module list 2>&1
# The system's compiler, which ParaView was built with.
GCC=$(gcc -dumpversion)
if [ "${GCC%%.*}" != 11 ]; then
  echo "gcc is version $GCC, not the system's 11: a module loaded another compiler" >&2
  exit 1
fi
VIS2=${PARAVIEW_DIR%/paraview-build-6.2.1/install}
mkdir -p "$P"
P=$(cd "$P" && pwd)
ARGS=(-DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_INSTALL_PREFIX="$P"
  -DCMAKE_BUILD_TYPE=Release -DENABLE_TIMERS=ON -DENABLE_ASCENT=OFF -DENABLE_CATALYST=ON
  -DENABLE_ADIOS2=ON -DENABLE_KOMBYNELITE=OFF -DBUILD_ANALYSIS_READER=OFF
  -Dcatalyst_DIR="$VIS2/catalyst-2.1.0/install/lib/cmake/catalyst-2.1"
  -DGS_CATALYST_IMPLEMENTATION_DIR="$PARAVIEW_DIR/lib/catalyst"
  -DVTK_DIR="$PARAVIEW_DIR/lib/cmake/paraview-6.2/vtk"
  -DADIOS2_DIR="$VIS2/adios2-2.13.0/install/lib/cmake/adios2")
# --fresh: keep nothing an earlier build found, perhaps in another ParaView.
cmake --fresh -S "$GS" -B "$P.build" "${ARGS[@]}"
cmake --build "$P.build" -j 16
cmake --install "$P.build"
cp "$HERE/MODULES-catalyst.sh" "$P/MODULES.sh"
echo "BUILD_DONE: GS_BIN_CATALYST=$P/gray-scott"
