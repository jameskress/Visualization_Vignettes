#!/bin/bash
# Run environment for the workstation (KW61316) Ascent vignette build (#182).
# Source it, then run $GS_BIN (= $GS_BIN_ASCENT); analysis-reader is there too.
# Ascent 0.9.6 (mesh-index patch, its own Viskores), ADIOS2 52de5a205-noarena and a
# minimal VTK with Viskores off, all from build-gs-deps.sh. Deliberately no ParaView
# on the library path: it would bring a second ADIOS2 and a second Viskores.
#   GS_DEPS           deps dir      (default ~/packages/vv-gs-deps)
#   GS_PREFIX_ASCENT  install prefix (default ~/packages/vv-gs-builds/install-ascent)
_d=${GS_DEPS:-$HOME/packages/vv-gs-deps}
_p=${GS_PREFIX_ASCENT:-$HOME/packages/vv-gs-builds/install-ascent}
if [ ! -x "$_p/gray-scott" ]; then
    echo "MODULES-ascent.sh: no build at $_p (build-gs-deps.sh, build-gs-ascent.sh)" >&2
    unset _d _p; return 1
fi
_a=$(dirname "$(find "$_d/adios2-52de5a205-noarena" -maxdepth 2 -name "libadios2_core.so" | head -1)")
_v=$(dirname "$(find "$_d/vtk-pv621-noviskores" -maxdepth 2 -name "libvtkCommonCore*.so" | head -1)")
export LD_LIBRARY_PATH=$_v:$_a${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
export GS_BIN=$_p/gray-scott
export GS_BIN_ASCENT=$GS_BIN
unset _d _p _a _v
