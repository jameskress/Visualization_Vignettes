#!/bin/bash
# #182: the libraries the two Gray-Scott vignette builds need on the KVL
# workstation, in one directory:
#   paraview-6.2.1/install   ParaView 6.2.1 superbuild from paraview-6.2.cmake, with
#                            Viskores and its own ADIOS2 2.12.1 on (as the site
#                            modules had until December 2026): the Catalyst
#                            binary's ParaView
#   vtk-pv621-noviskores     the five VTK modules gray-scott needs, built from that
#                            ParaView's VTK source with Viskores off: the Ascent
#                            binary's VTK (Ascent brings its own Viskores; the same
#                            role as sites/ibex/build-vtk-noviskores.sh)
#   adios2-52de5a205-noarena ADIOS2 release_213 at 52de5a205 with b0c82ae5a
#                            (the SST reader's persistent read arena) reverted,
#                            the same source Shaheen and Ibex use
#   ascent-0.9.6-meshindex   Ascent 0.9.6 with the repository's mesh-index patch
#                            and its own Conduit 0.9.9 and Viskores 1.2.0
# The toolchain is the workstation's: GCC 11.4 and Open MPI 4.1.2, the same as
# its ParaView. A part that is already installed is reused, not rebuilt.
#
#   build-gs-deps.sh <deps dir> [--jobs N] [--only paraview|vtk|adios2|ascent]
#
# CMake 3.26 or newer is needed (the Catalyst in ParaView 6.2.1's superbuild): put it
# first on PATH, e.g.
#   PATH=~/packages/cmake-3.31.9-linux-x86_64/bin:$PATH build-gs-deps.sh ~/packages/vv-gs-deps
set -e -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
GS=$(cd "$HERE/../.." && pwd)
D=${1:?usage: build-gs-deps.sh <deps dir> [--jobs N] [--only paraview|vtk|adios2|ascent]}
shift
JOBS=32
ONLY=""
while [ $# -gt 0 ]; do
    case "$1" in
        --jobs) JOBS=${2:?}; shift 2 ;;
        --only) ONLY=${2:?}; shift 2 ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
    esac
done
case "$ONLY" in
    ""|paraview|vtk|adios2|ascent) ;;
    # A misspelt part would match nothing and print BUILD_DONE having built nothing.
    *) echo "unknown --only part '$ONLY' (paraview, vtk, adios2 or ascent)" >&2; exit 2 ;;
esac
want() { [ -z "$ONLY" ] || [ "$ONLY" = "$1" ]; }
mkdir -p "$D"
D=$(cd "$D" && pwd)
cmake_version=$(cmake --version | awk 'NR==1{print $3}')
[ "$(printf '%s\n3.26\n' "$cmake_version" | sort -V | head -1)" = 3.26 ] \
    || { echo "CMake $cmake_version is too old: ParaView 6.2.1's Catalyst needs 3.26 or newer (see the header)" >&2; exit 1; }

if want paraview; then
    PV=$D/paraview-6.2.1
    # Reused only when the whole superbuild finished: Catalyst installs its
    # config before ParaView builds, so that file alone would hide a failed
    # or interrupted ParaView build from the next run.
    if [ -f "$PV/.vv-build-complete" ]; then
        echo "== ParaView 6.2.1: reusing $PV/install"
    else
        echo "== ParaView 6.2.1 superbuild"
        [ -d "$D/paraview-superbuild" ] || git clone -q --recursive -b v6.2.1 \
            https://gitlab.kitware.com/paraview/paraview-superbuild.git "$D/paraview-superbuild"
        # Also for a checkout left by a clone that failed in a submodule.
        git -C "$D/paraview-superbuild" submodule update --init --recursive
        mkdir -p "$PV" && cd "$PV"
        cmake -G Ninja -C "$HERE/paraview-6.2.cmake" -Dparaview_SOURCE_SELECTION=6.2.1 \
            "$D/paraview-superbuild"
        ninja -j "$JOBS"
        date -u +%FT%TZ > "$PV/.vv-build-complete"
    fi
fi

if want vtk; then
    V=$D/vtk-pv621-noviskores
    SRC=$D/paraview-6.2.1/superbuild/paraview/src/VTK
    # vtk-config.cmake is installed before vtk-prefix.cmake, which it needs:
    # only the marker written after the install says the install finished.
    if [ -f "$V/.vv-install-complete" ]; then
        echo "== VTK without Viskores: reusing $V"
    else
        [ -d "$SRC" ] || { echo "no ParaView VTK source at $SRC (build --only paraview first)" >&2; exit 1; }
        echo "== VTK (five modules, Viskores off) from ParaView 6.2.1's VTK source"
        cmake -S "$SRC" -B "$V.build" -DCMAKE_BUILD_TYPE=Release \
          -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_INSTALL_PREFIX="$V" \
          -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF -DVTK_BUILD_ALL_MODULES=OFF \
          -DVTK_GROUP_ENABLE_Imaging=DONT_WANT -DVTK_GROUP_ENABLE_MPI=DONT_WANT \
          -DVTK_GROUP_ENABLE_Qt=DONT_WANT -DVTK_GROUP_ENABLE_Rendering=DONT_WANT \
          -DVTK_GROUP_ENABLE_StandAlone=DONT_WANT -DVTK_GROUP_ENABLE_Views=DONT_WANT \
          -DVTK_GROUP_ENABLE_Web=DONT_WANT -DVTK_MODULE_ENABLE_VTK_CommonCore=YES \
          -DVTK_MODULE_ENABLE_VTK_IOXML=YES -DVTK_MODULE_ENABLE_VTK_IOParallelXML=YES \
          -DVTK_MODULE_ENABLE_VTK_ParallelMPI=YES -DVTK_MODULE_ENABLE_VTK_FiltersCore=YES \
          -DVTK_USE_MPI=ON -DVTK_WRAP_PYTHON=OFF -DVTK_ENABLE_VISKORES=OFF \
          -DVTK_SMP_IMPLEMENTATION_TYPE=Sequential
        cmake --build "$V.build" -j "$JOBS"
        cmake --install "$V.build"
        date -u +%FT%TZ > "$V/.vv-install-complete"
    fi
fi

if want adios2; then
    A=$D/adios2-52de5a205-noarena
    if [ -f "$A/lib/cmake/adios2/adios2-config.cmake" ] || [ -f "$A/lib64/cmake/adios2/adios2-config.cmake" ]; then
        echo "== ADIOS2: reusing $A"
    else
        echo "== ADIOS2 52de5a205, persistent read arena reverted"
        S=$D/adios2.src
        [ -d "$S/.git" ] || { rm -rf "$S"; git clone -q https://github.com/ornladios/ADIOS2.git "$S"; }
        # Prepared means: 52de5a205 with b0c82ae5a reverted on top. A run
        # stopped between the clone and the revert leaves some other tree, which
        # is reset and prepared again rather than built as it is.
        adios2_prepared() {
            # The message is read first: under pipefail, "git log | grep -q"
            # can fail on SIGPIPE when grep stops reading early.
            local message
            message=$(git -C "$S" log -1 --format=%B HEAD)
            [ "$(git -C "$S" rev-parse -q --verify 'HEAD^' 2>/dev/null)" = "$(git -C "$S" rev-parse 52de5a205)" ] &&
                [[ $message == *"This reverts commit $(git -C "$S" rev-parse b0c82ae5a)"* ]] &&
                [ -z "$(git -C "$S" status --porcelain)" ]
        }
        if ! adios2_prepared; then
            git -C "$S" revert --abort 2>/dev/null || true
            git -C "$S" checkout -q -f 52de5a205
            git -C "$S" -c user.name=vv -c user.email=vv@localhost revert --no-edit b0c82ae5a
            adios2_prepared || { echo "could not prepare $S (52de5a205 with b0c82ae5a reverted); remove it and rerun" >&2; exit 1; }
        fi
        # The same minimal transport build as sites/shaheen/build-adios2.sh.
        cmake -S "$S" -B "$A.build" -DCMAKE_C_COMPILER=mpicc -DCMAKE_CXX_COMPILER=mpicxx \
            -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON -DCMAKE_INSTALL_PREFIX="$A" \
            -DADIOS2_USE_MPI=ON -DADIOS2_USE_SST=ON -DADIOS2_USE_Fortran=OFF -DADIOS2_USE_Python=OFF \
            -DBUILD_TESTING=OFF -DADIOS2_BUILD_EXAMPLES=OFF \
            -DADIOS2_USE_CURL=OFF -DADIOS2_USE_HDF5=OFF -DADIOS2_USE_HDF5_VOL=OFF \
            -DADIOS2_USE_BZip2=OFF -DADIOS2_USE_PNG=OFF -DADIOS2_USE_Blosc2=OFF \
            -DADIOS2_USE_ZFP=OFF -DADIOS2_USE_SZ=OFF -DADIOS2_USE_SZ3=OFF -DADIOS2_USE_MGARD=OFF \
            -DADIOS2_USE_Campaign=OFF -DADIOS2_USE_ZeroMQ=OFF -DADIOS2_USE_DataMan=OFF \
            -DADIOS2_USE_OpenSSL=OFF -DADIOS2_USE_Sodium=OFF -DADIOS2_USE_AWSSDK=OFF \
            -DADIOS2_USE_XRootD=OFF -DADIOS2_USE_DAOS=OFF -DADIOS2_USE_Kokkos=OFF \
            -DADIOS2_USE_LIBPRESSIO=OFF -DADIOS2_USE_Caliper=OFF -DADIOS2_USE_UCX=OFF
        cmake --build "$A.build" -j "$JOBS"
        cmake --install "$A.build"
    fi
fi

if want ascent; then
    I=$D/ascent-0.9.6-meshindex
    # AscentConfig.cmake is installed before ascent.cmake, which it needs:
    # only the marker written after the helper succeeds says Ascent is done.
    if [ -f "$I/.vv-install-complete" ]; then
        echo "== Ascent: reusing $I"
    else
        echo "== Ascent 0.9.6 with the mesh-index patch"
        S=$I.src
        [ -d "$S" ] || git clone -q --recursive --shallow-submodules --depth 1 -b v0.9.6 \
            https://github.com/Alpine-DAV/ascent.git "$S"
        # Also for a checkout left by a clone that failed in a submodule (src/blt).
        git -C "$S" submodule update --init --recursive --depth 1
        P=$GS/sites/shaheen/patches/ascent-0.9.6-local-mesh-index.patch
        if git -C "$S" apply --check "$P" 2>/dev/null; then
            git -C "$S" apply "$P"
        else
            git -C "$S" apply --check -R "$P" 2>/dev/null \
                || { echo "$P neither applies to nor is applied in $S" >&2; exit 1; }
        fi
        cat > "$S/workstation-host-config.cmake" << 'EOL'
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -std=c++17" CACHE STRING "C++ Compiler Flags" FORCE)
EOL
        # No marker: a previous install stopped part way. build_ascent.sh skips
        # Ascent and each dependency whose install or source directory exists
        # (sources under its prefix, $I.build), so a half-installed or
        # half-extracted one would fail every retry; start both afresh.
        rm -rf "$I" "$I.build"
        mkdir -p "$I"
        (cd "$S" && env CC=gcc CXX=g++ prefix="$I.build" install_dir="$I" build_config=Release \
            build_jobs="$JOBS" enable_mpi=ON enable_openmp=ON enable_64bit_ids=OFF \
            ./scripts/build_ascent/build_ascent.sh -H workstation-host-config.cmake)
        date -u +%FT%TZ > "$I/.vv-install-complete"
    fi
fi
echo BUILD_DONE
