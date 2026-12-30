#!/bin/bash
# Run environment of the Ascent build of Gray-Scott on Ibex, for the in situ
# vignettes (#182). Source it, then run $GS_BIN (= $GS_BIN_ASCENT);
# analysis-reader is beside it. build-gs-ascent.sh copies this file into the
# install as MODULES.sh, where it runs the gray-scott beside it. Sourced from
# the repository, it runs the install named at the end.
# Built with GCC 13.2.0 and Open MPI 4.1.4: Ascent 0.9.6 + mesh-index patch (own Viskores
# 1.2.0, 32-bit IDs), Conduit 0.9.9, ADIOS2 52de5a205-noarena and a minimal VTK with
# Viskores off, all in /ibex/user/kressjm/vv-gs-builds/deps. Deliberately no ParaView
# module: it would put a second ADIOS2 and a second Viskores on LD_LIBRARY_PATH.
module purge
# These two are in the GPU nodes' module tree, which the CPU nodes and the CPU
# login node do not list.
module use /sw/rl9g/modulefiles/compilers /sw/rl9g/modulefiles/libs
module load openmpi/4.1.4/gnu11.2.1-cuda11.8
module load gcc/13.2.0
_gcc=$(gcc -dumpversion) || _gcc=none
if [ "${_gcc%%.*}" != 13 ]; then   # a load that fails can still return 0
  echo "${BASH_SOURCE[0]}: gcc is version $_gcc, not 13" >&2
  unset _gcc
  return 1
fi
unset _gcc
case "$(mpirun --version 2>&1)" in
  *" 4.1.4"*) ;;
  *) echo "${BASH_SOURCE[0]}: mpirun is not Open MPI 4.1.4's: its module did not load" >&2; return 1 ;;
esac
export OMPI_MCA_opal_warn_on_missing_libcuda=0   # the CUDA Open MPI on CPU nodes
export LD_LIBRARY_PATH=/ibex/user/kressjm/vv-gs-builds/deps/vtk-pv621-noviskores/lib64:/ibex/user/kressjm/vv-gs-builds/deps/vtk-pv621-noviskores/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
GS_BIN=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/gray-scott
[ "${BASH_SOURCE[0]##*/}" != MODULES-ascent.sh ] || GS_BIN=/ibex/user/kressjm/vv-gs-builds/ascent-0.9.6/gray-scott
export GS_BIN
export GS_BIN_ASCENT=$GS_BIN
