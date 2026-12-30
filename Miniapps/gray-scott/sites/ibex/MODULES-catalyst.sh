#!/bin/bash
# Run environment of the Catalyst build of Gray-Scott on Ibex, for the in situ
# vignettes. Source it, then run $GS_BIN (= $GS_BIN_CATALYST).
# build-gs-catalyst.sh copies this file into the install as MODULES.sh, where
# it runs the gray-scott beside it. Sourced from the repository, it runs the
# install named at the end.
#
# The binary runs with the ParaView it was built with and no other: libraries
# of two ParaView builds in one process abort. So this names one build of the
# site's ParaView 6.2.1, not the module's default, which moves (the same
# version, rebuilt). No Ascent here: MODULES-ascent.sh is for that build.
_vis2=/sw/vis2/ibex-rl9-gpu.2026.12.4
_pv=$_vis2/paraview-build-6.2.1/install
module purge
module use "$_vis2/modules"
module load paraview/6.2.1-gnu-mesa              # and its Open MPI 4.1.4
export OMPI_MCA_opal_warn_on_missing_libcuda=0   # the CUDA Open MPI on CPU nodes
if [ "${PARAVIEW_DIR:-}" != "$_pv" ]; then
  echo "${BASH_SOURCE[0]}: paraview/6.2.1-gnu-mesa is ${PARAVIEW_DIR:-not loaded}, not $_pv" >&2
  unset _vis2 _pv
  return 1
fi
GS_BIN=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/gray-scott
[ "${BASH_SOURCE[0]##*/}" != MODULES-catalyst.sh ] || GS_BIN=/ibex/user/kressjm/vv-gs-builds/catalyst-pv${_vis2#*.}/gray-scott
export GS_BIN
export GS_BIN_CATALYST=$GS_BIN
export GS_CATALYST_LIB_PATH=$_pv/lib/catalyst
export CATALYST_LIB=$GS_CATALYST_LIB_PATH
export GS_PVBATCH=$_pv/bin/pvbatch
unset _vis2 _pv
