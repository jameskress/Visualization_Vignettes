#!/bin/bash
# Run environment of the Ascent build of Gray-Scott on Shaheen III, for the in
# situ vignettes. Source it, then run $GS_BIN (= $GS_BIN_ASCENT);
# analysis-reader is beside it. Copied into the install as MODULES.sh
# (README.md, "Vignette builds"), it runs the gray-scott beside it. Sourced
# from the repository, it runs the install named at the end.
#
# No ParaView module: it would put a second ADIOS2 and a second Viskores in
# the environment.
[ "${PE_ENV:-}" = GNU ] || module swap "PrgEnv-$(echo "${PE_ENV:-cray}" | tr '[:upper:]' '[:lower:]')" PrgEnv-gnu/8.6.0
module unload gcc-native
module load gcc-native/13.2
module unload cray-python
module unload cray-libsci
module unload paraview
if [ "${PE_ENV:-}" != GNU ]; then   # a swap that fails can still return 0
  echo "${BASH_SOURCE[0]}: the programming environment is ${PE_ENV:-not set}, not GNU" >&2
  return 1
fi
GS_BIN=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/gray-scott
[ "${BASH_SOURCE[0]##*/}" != MODULES-ascent.sh ] || GS_BIN=/scratch/kressjm/vv-gs-builds/ascent-0.9.6/gray-scott
export GS_BIN
export GS_BIN_ASCENT=$GS_BIN
