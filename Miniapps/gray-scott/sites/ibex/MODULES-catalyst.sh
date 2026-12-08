#!/bin/bash
# Run environment for this Gray-Scott install (#182, Ibex, Catalyst vignette build).
# Source it, then run $GS_BIN (= $GS_BIN_CATALYST).
# Built with GCC 13.2.0 against the site ParaView 6.2.1 module, 2026.12 build (shared,
# Viskores on; /sw/vis2/ibex-rl9-gpu.2026.12) and its Open MPI 4.1.4. Linked against the
# ADIOS2 2.12.1 that ParaView ships (one ADIOS2 per process, #247). No Ascent here: use
# ../install-pv202612-ascent for that.
module purge
module load paraview/6.2.1-gnu-mesa   # 2026.12; also loads openmpi/4.1.4/gnu11.2.1-cuda11.8
module load gcc/13.2.0                # GCC 13 libstdc++/libgomp, which the binary needs
export OMPI_MCA_opal_warn_on_missing_libcuda=0   # the CUDA Open MPI on CPU nodes
_pv=/sw/vis2/ibex-rl9-gpu.2026.12/paraview-build-6.2.1/install
# The module itself must be 2026.12: this binary and a 2026.11 libcatalyst-paraview.so in
# one process abort in protobuf (jobs 57485372-4).
case "${PARAVIEW_DIR:-}" in
  "$_pv") ;;
  *) echo "MODULES.sh: paraview/6.2.1-gnu-mesa is not the 2026.12 build (PARAVIEW_DIR=${PARAVIEW_DIR:-unset})" >&2
     unset _pv; return 1 ;;
esac
export GS_BIN=/ibex/user/kressjm/vv-gs-builds/b33ee2b9/install-pv202612-catalyst/gray-scott
export GS_BIN_CATALYST=$GS_BIN
export GS_CATALYST_LIB_PATH=$_pv/lib/catalyst
export CATALYST_LIB=$GS_CATALYST_LIB_PATH
export GS_PVBATCH=$_pv/bin/pvbatch
unset _pv
