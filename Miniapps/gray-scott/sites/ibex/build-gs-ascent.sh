#!/bin/bash
# #182 Gray-Scott, Ibex, Ascent vignette build (and the analysis reader). Ascent 0.9.6 +
# mesh-index patch with its own Viskores 1.2.0 (32-bit IDs), ADIOS2 52de5a205-noarena, and a
# minimal VTK with Viskores off (deps/vtk-pv621-noviskores). No ParaView module in the
# environment: since 2026.12 the site ParaView has Viskores on, and its VTK config defines
# the viskores:: targets Ascent's config then cannot complete.
set -e -o pipefail
D=/ibex/user/kressjm/vv-gs-builds/deps
G=/ibex/user/kressjm/vv-gs-builds/b33ee2b9/Miniapps/gray-scott
P=/ibex/user/kressjm/vv-gs-builds/b33ee2b9/install-pv202612-ascent
module purge
# As in MODULES-ascent.sh: the tree that has these modules.
module use /sw/rl9g/modulefiles/compilers /sw/rl9g/modulefiles/libs
module load openmpi/4.1.4/gnu11.2.1-cuda11.8
module load gcc/13.2.0
module load cmake/3.28.4/gnu-11.3.1
module list 2>&1
VTKDIR=$(find "$D/vtk-pv621-noviskores" -path "*/cmake/vtk-*/vtk-config.cmake" -printf "%h\n" | head -1)
mkdir -p $G/build-gs-pv202612-ascent && cd $G/build-gs-pv202612-ascent
cmake -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_INSTALL_PREFIX=$P \
  -DCMAKE_BUILD_TYPE=Release -DENABLE_TIMERS=ON -DENABLE_ASCENT=ON -DENABLE_CATALYST=OFF \
  -DENABLE_ADIOS2=ON -DENABLE_KOMBYNELITE=OFF -DBUILD_ANALYSIS_READER=ON \
  -DVTK_DIR="$VTKDIR" \
  -DAscent_DIR=$D/ascent-0.9.6-gcc13-meshindex/ascent-checkout/lib/cmake/ascent \
  -DADIOS2_DIR=$D/adios2-52de5a205-noarena-gcc13/lib64/cmake/adios2 \
  -DCMAKE_EXE_LINKER_FLAGS="-Wl,-rpath,/sw/rl9g/gcc/13.2.0/rl9_binary/lib64" \
  -DFETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON=$D/nlohmann_json-v3.11.3 $G
cmake --build . -j 24
cmake --install .
echo BUILD_DONE
