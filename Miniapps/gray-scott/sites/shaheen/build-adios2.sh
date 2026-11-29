#!/bin/bash
# Build ADIOS2 for Shaheen III with GCC 13 (sites/shaheen/README.md, "ADIOS2"):
# a minimal transport build (MPI, SST, BP5). curl, HDF5, OpenSSL and the
# compressors stay off: the ParaView superbuild bundles its own curl and HDF5,
# and the system ones would share a soname with them in one process.
#
#   build-adios2.sh <ADIOS2 git checkout at the pinned commit> <install dir> [--jobs N]
#
# The checkout's commit goes into the install's build-provenance.json, with
# the options below, after the installed libraries pass the compiler check.
set -e
set -o pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SRC=${1:?usage: build-adios2.sh <source checkout> <install dir> [--jobs N]}
I=${2:?usage: build-adios2.sh <source checkout> <install dir> [--jobs N]}
JOBS=32
[ "${3:-}" = --jobs ] && JOBS=${4:?}
SRC=$(cd "$SRC" && pwd)
[ -e "$I" ] && { echo "$I exists; not overwriting an install runs may have used." >&2; exit 1; }
mkdir -p "$I"
I=$(cd "$I" && pwd)
B=$I.build

# shellcheck source=/dev/null
source "$HERE/build-provenance.sh"
bp_env_gnu
CONFIG=(-DCMAKE_C_COMPILER=cc -DCMAKE_CXX_COMPILER=CC
  -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON -DCMAKE_INSTALL_PREFIX="$I"
  -DADIOS2_USE_MPI=ON -DADIOS2_USE_SST=ON -DADIOS2_USE_Fortran=OFF -DADIOS2_USE_Python=OFF
  -DBUILD_TESTING=OFF -DADIOS2_BUILD_EXAMPLES=OFF
  -DADIOS2_USE_CURL=OFF -DADIOS2_USE_HDF5=OFF -DADIOS2_USE_HDF5_VOL=OFF
  -DADIOS2_USE_BZip2=OFF -DADIOS2_USE_PNG=OFF -DADIOS2_USE_Blosc2=OFF
  -DADIOS2_USE_ZFP=OFF -DADIOS2_USE_SZ=OFF -DADIOS2_USE_SZ3=OFF -DADIOS2_USE_MGARD=OFF
  -DADIOS2_USE_Campaign=OFF -DADIOS2_USE_ZeroMQ=OFF -DADIOS2_USE_DataMan=OFF
  -DADIOS2_USE_OpenSSL=OFF -DADIOS2_USE_Sodium=OFF -DADIOS2_USE_AWSSDK=OFF
  -DADIOS2_USE_XRootD=OFF -DADIOS2_USE_DAOS=OFF -DADIOS2_USE_Kokkos=OFF
  -DADIOS2_USE_LIBPRESSIO=OFF -DADIOS2_USE_Caliper=OFF -DADIOS2_USE_UCX=OFF)
rm -rf "$B"
cmake -S "$SRC" -B "$B" "${CONFIG[@]}"
cmake --build "$B" -j "$JOBS"
cmake --install "$B"
echo "== system libraries linked (expect no curl, HDF5 or OpenSSL):"
# Diagnostic only: an install with only lib64/ (or lib/), or no system
# library at all, must not stop the build under set -e and pipefail.
for f in "$I"/lib64/libadios2_*.so "$I"/lib/libadios2_*.so; do
    [ -e "$f" ] || continue
    ldd "$f"
done 2>/dev/null | awk '{print $3}' | { grep -E "^/usr|^/lib" || true; } | sort -u
bp_check_install "$I"
bp_write "$I" adios2 "$SRC" -- cmake "${CONFIG[@]}"
echo BUILD_DONE
