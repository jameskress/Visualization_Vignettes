#!/bin/bash
# Build this checkout's Gray-Scott with Catalyst on Shaheen III, for the in
# situ vignettes (README.md, "Vignette builds"). A few minutes on a login node:
#
#   build-gs-catalyst.sh <install prefix>
#
# It links the site ParaView 6.2.1 named in MODULES-catalyst.sh, that build's
# Catalyst library, and the one ADIOS2 ParaView itself uses (two in a process
# corrupt the heap at exit, #247). No Ascent: its Viskores would clash with
# ParaView's. build-gray-scott.sh does the build, checks it and records its
# provenance; the install gets MODULES-catalyst.sh as its MODULES.sh.
set -e -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
P=${1:?usage: build-gs-catalyst.sh <install prefix>}
if [ -n "$(ls -A "$P" 2>/dev/null)" ]; then
  echo "$P is not empty; not overwriting an install runs may have used." \
       "Name a new one, or remove it if a build failed there." >&2
  exit 1
fi
VIS2=$(sed -n 's/^_vis2=//p' "$HERE/MODULES-catalyst.sh")
PV=$VIS2/paraview-build-6.2.1/install
# --fresh: keep nothing an earlier build found, perhaps in another ParaView.
bash "$HERE/build-gray-scott.sh" "build-gs-catalyst-$(basename "$P")" "$P" --fresh \
  -DCMAKE_BUILD_TYPE=Release -DENABLE_ASCENT=OFF -DENABLE_CATALYST=ON -DENABLE_ADIOS2=ON \
  -DBUILD_ANALYSIS_READER=OFF \
  -Dcatalyst_DIR="$VIS2/catalyst-2.1.0/install/lib/cmake/catalyst-2.1" \
  -DGS_CATALYST_IMPLEMENTATION_DIR="$PV/lib/catalyst" \
  -DVTK_DIR="$PV/lib/cmake/paraview-6.2/vtk" \
  -DADIOS2_DIR="$VIS2/adios2-2.13.0/install/lib/cmake/adios2" \
  -DTBB_DIR="$VIS2/tbb-2021.13.1/install/lib/cmake/TBB" \
  -DPython3_ROOT_DIR="$PV" -DPython3_EXECUTABLE="$PV/bin/python3"
P=$(cd "$P" && pwd)
cp "$HERE/MODULES-catalyst.sh" "$P/MODULES.sh"
echo "BUILD_DONE: GS_BIN_CATALYST=$P/gray-scott"
