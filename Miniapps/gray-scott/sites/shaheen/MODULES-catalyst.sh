#!/bin/bash
# Run environment of the Catalyst build of Gray-Scott on Shaheen III, for the
# in situ vignettes. Source it, then run $GS_BIN (= $GS_BIN_CATALYST).
# build-gs-catalyst.sh copies this file into the install as MODULES.sh, where
# it runs the gray-scott beside it. Sourced from the repository, it runs the
# install named at the end.
#
# The binary runs with the ParaView it was built with and no other: libraries
# of two ParaView builds in one process abort. So this names one build of the
# site's ParaView 6.2.1, not the module's default, which moves (the same
# version, rebuilt).
_vis2=/sw/vis2/shaheen3.2026.12.3
_pv=$_vis2/paraview-build-6.2.1/install
[ "${PE_ENV:-}" = GNU ] || module swap "PrgEnv-$(echo "${PE_ENV:-cray}" | tr '[:upper:]' '[:lower:]')" PrgEnv-gnu/8.6.0
module unload gcc-native
module load gcc-native/13.2
module unload cray-python   # ParaView has its own Python
module unload cray-libsci
module unload paraview
module use "$_vis2/modules"
module load paraview/6.2.1-mesa
export CRAYPE_LINK_TYPE=dynamic
_gcc=$(gcc -dumpversion) || _gcc=none
if [ "${PE_ENV:-}" != GNU ] || [ "${_gcc%%.*}" != 13 ]; then   # a module that fails can still return 0
  echo "${BASH_SOURCE[0]}: the compiler is gcc $_gcc in the environment ${PE_ENV:-(not set)}, not gcc 13 in GNU" >&2
  unset _vis2 _pv _gcc
  return 1
fi
unset _gcc
if [ "${PARAVIEW_DIR:-}" != "$_pv" ]; then
  echo "${BASH_SOURCE[0]}: paraview/6.2.1-mesa is ${PARAVIEW_DIR:-not loaded}, not $_pv" >&2
  unset _vis2 _pv
  return 1
fi
GS_BIN=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/gray-scott
[ "${BASH_SOURCE[0]##*/}" != MODULES-catalyst.sh ] || GS_BIN=/scratch/kressjm/vv-gs-builds/catalyst-pv${_vis2#*.}/gray-scott
export GS_BIN
export GS_BIN_CATALYST=$GS_BIN
export GS_CATALYST_LIB_PATH=$_pv/lib/catalyst
export CATALYST_LIB=$GS_CATALYST_LIB_PATH
export GS_PVBATCH=$_pv/bin/pvbatch
unset _vis2 _pv
