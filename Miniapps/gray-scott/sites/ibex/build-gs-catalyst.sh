#!/bin/bash
# #182 Gray-Scott, Ibex, Catalyst vignette build against the site ParaView 6.2.1 2026.12
# (shared, Viskores on). Linked against the ADIOS2 2.12.1 that ParaView ships, so one
# ADIOS2 per process (#247). No Ascent: its Viskores would clash with ParaView's.
set -e -o pipefail
D=/ibex/user/kressjm/vv-gs-builds/deps
G=/ibex/user/kressjm/vv-gs-builds/ee3dff5d/Miniapps/gray-scott
P=/ibex/user/kressjm/vv-gs-builds/ee3dff5d/install-pv202612-catalyst
R=/sw/vis2/ibex-rl9-gpu.2026.12/paraview-build-6.2.1/install
# shellcheck source=/dev/null
source "$D/env-gcc13.sh"
module list 2>&1
mkdir -p $G/build-gs-pv202612-catalyst && cd $G/build-gs-pv202612-catalyst
cmake -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_INSTALL_PREFIX=$P \
  -DCMAKE_BUILD_TYPE=Release -DENABLE_TIMERS=ON -DENABLE_ASCENT=OFF -DENABLE_CATALYST=ON \
  -DENABLE_ADIOS2=ON -DENABLE_KOMBYNELITE=OFF -DBUILD_ANALYSIS_READER=OFF \
  -Dcatalyst_DIR=$R/lib/cmake/catalyst-2.0 -DVTK_DIR=$R/lib/cmake/paraview-6.2/vtk \
  -DADIOS2_DIR=$R/lib/cmake/adios2 \
  -DCMAKE_EXE_LINKER_FLAGS="-Wl,-rpath,/sw/rl9g/gcc/13.2.0/rl9_binary/lib64" \
  -DFETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON=$D/nlohmann_json-v3.11.3 $G
cmake --build . -j 24
cmake --install .
echo BUILD_DONE
