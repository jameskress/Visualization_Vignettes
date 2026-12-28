#!/bin/bash
# Run environment for this Gray-Scott install (#182, Ibex, Ascent vignette build).
# Source it, then run $GS_BIN (= $GS_BIN_ASCENT); analysis-reader is here too.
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
export OMPI_MCA_opal_warn_on_missing_libcuda=0   # the CUDA Open MPI on CPU nodes
export LD_LIBRARY_PATH=/ibex/user/kressjm/vv-gs-builds/deps/vtk-pv621-noviskores/lib64:/ibex/user/kressjm/vv-gs-builds/deps/vtk-pv621-noviskores/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
export GS_BIN=/ibex/user/kressjm/vv-gs-builds/b33ee2b9/install-pv202612-ascent/gray-scott
export GS_BIN_ASCENT=$GS_BIN
