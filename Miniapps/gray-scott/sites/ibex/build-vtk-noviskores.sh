#!/bin/bash
#SBATCH -N 1
#SBATCH -c 32
#SBATCH --mem=64G
#SBATCH --time=02:00:00
#SBATCH -J vtk-noviskores
#SBATCH -o /ibex/user/kressjm/vv-gs-builds/deps/build-vtk-noviskores.%j.log
# #182: minimal VTK (the five modules gray-scott needs) with Viskores off, for the
# Ibex Ascent-only gray-scott. Source: the VTK in the site ParaView 6.2.1 superbuild
# (2026.12), read only. Same GCC 13.2.0 + Open MPI 4.1.4 as the other deps.
set -e -o pipefail
D=/ibex/user/kressjm/vv-gs-builds/deps
module purge
# As in MODULES-ascent.sh: the tree that has these modules. No ParaView: its
# VTK would be found.
module use /sw/rl9g/modulefiles/compilers /sw/rl9g/modulefiles/libs
module load openmpi/4.1.4/gnu11.2.1-cuda11.8
module load gcc/13.2.0
module load cmake/3.28.4/gnu-11.3.1
module list 2>&1
# A module that fails can still return 0.
case "$(gcc -dumpversion) $(mpirun --version 2>&1)" in
  13*" 4.1.4"*) ;;
  *) echo "GCC 13 and Open MPI 4.1.4 did not both load" >&2; exit 1 ;;
esac
SRC=/sw/vis2/ibex-rl9-gpu.2026.12/paraview-build-6.2.1/superbuild/paraview/src/VTK
B=$D/vtk-pv621-noviskores.build; I=$D/vtk-pv621-noviskores
mkdir -p $B && cd $B
cmake $SRC -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ \
  -DCMAKE_INSTALL_PREFIX=$I -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF \
  -DVTK_BUILD_ALL_MODULES=OFF -DVTK_GROUP_ENABLE_Imaging=DONT_WANT -DVTK_GROUP_ENABLE_MPI=DONT_WANT \
  -DVTK_GROUP_ENABLE_Qt=DONT_WANT -DVTK_GROUP_ENABLE_Rendering=DONT_WANT -DVTK_GROUP_ENABLE_StandAlone=DONT_WANT \
  -DVTK_GROUP_ENABLE_Views=DONT_WANT -DVTK_GROUP_ENABLE_Web=DONT_WANT \
  -DVTK_MODULE_ENABLE_VTK_CommonCore=YES -DVTK_MODULE_ENABLE_VTK_IOXML=YES \
  -DVTK_MODULE_ENABLE_VTK_IOParallelXML=YES -DVTK_MODULE_ENABLE_VTK_ParallelMPI=YES \
  -DVTK_MODULE_ENABLE_VTK_FiltersCore=YES -DVTK_USE_MPI=ON -DVTK_WRAP_PYTHON=OFF \
  -DVTK_ENABLE_VISKORES=OFF -DVTK_SMP_IMPLEMENTATION_TYPE=Sequential
cmake --build . -j 32
cmake --install .
grep -c -i viskores $I/lib64/cmake/vtk-*/VTK-targets.cmake $I/lib/cmake/vtk-*/VTK-targets.cmake 2>/dev/null || true
echo BUILD_DONE
