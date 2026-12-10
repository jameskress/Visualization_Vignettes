#!/bin/bash
# Run environment for the workstation (KW61316) Catalyst vignette build (#182).
# Source it, then run $GS_BIN (= $GS_BIN_CATALYST). No module system here: it
# points at the deps from build-gs-deps.sh and the install from
# build-gs-catalyst.sh, defaulting to the locations the RUNBOOK uses:
#   GS_DEPS             deps dir      (default ~/packages/vv-gs-deps)
#   GS_PREFIX_CATALYST  install prefix (default ~/packages/vv-gs-builds/install-catalyst)
_d=${GS_DEPS:-$HOME/packages/vv-gs-deps}
_pv=$_d/paraview-6.2.1/install
_p=${GS_PREFIX_CATALYST:-$HOME/packages/vv-gs-builds/install-catalyst}
if [ ! -x "$_p/gray-scott" ] || [ ! -d "$_pv/lib/catalyst" ]; then
    echo "MODULES-catalyst.sh: no build at $_p or no ParaView 6.2.1 at $_pv (build-gs-deps.sh, build-gs-catalyst.sh)" >&2
    unset _d _pv _p; return 1
fi
# ParaView's own lib holds its ADIOS2 2.12.1 too: the binary's only ADIOS2.
export LD_LIBRARY_PATH=$_pv/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
export GS_BIN=$_p/gray-scott
export GS_BIN_CATALYST=$GS_BIN
export GS_CATALYST_LIB_PATH=$_pv/lib/catalyst
export CATALYST_LIB=$GS_CATALYST_LIB_PATH
export GS_PVBATCH=$_pv/bin/pvbatch
unset _d _pv _p
