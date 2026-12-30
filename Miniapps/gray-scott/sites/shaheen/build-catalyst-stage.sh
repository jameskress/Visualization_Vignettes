#!/bin/bash
# Pack a ParaView install's lib/ for node-local staging
# (generate_experiments.py --catalyst-stage; sites/shaheen/README.md,
# "Catalyst node-local staging"). Usage: build-catalyst-stage.sh <install>
# where <install> holds lib/catalyst, e.g.
# software/paraview-6.2.1-gcc13-build/install. Writes, beside the build
# directory that holds <install>:
#   <build dir>-lib.tar         lib/ without debug files and static archives,
#                               its library paths made relative (below)
#   <build dir>-lib.tar.sha256  its checksum, recorded in each run's settings
# Run once per ParaView install; an existing tarball is never overwritten,
# since runs have recorded its checksum. Needs chrpath.
set -e
I=${1:?usage: build-catalyst-stage.sh <ParaView install with lib/catalyst>}
I=$(cd "$I" && pwd)
L=$I/lib
[ -d "$L/catalyst" ] || { echo "$L/catalyst not found" >&2; exit 1; }
command -v chrpath >/dev/null || { echo "chrpath not found" >&2; exit 1; }
T=$(dirname "$I")-lib.tar
# One build at a time per tarball: the lock is held from the check below to
# the final mv, so two runs never publish over each other.
mkdir "$T.lock" 2>/dev/null || { echo "$T.lock exists: another build is running (or remove it)" >&2; exit 1; }
trap 'rmdir "$T.lock"' EXIT
if [ -e "$T" ]; then
    echo "$T exists; not overwriting a tarball runs may have used." >&2
    exit 1
fi
W=$(mktemp -d "$T.work.XXXXXX")
trap 'rm -rf "$W" "$T.tmp"; rmdir "$T.lock"' EXIT
# .debug (separate debug info) and *.a (static archives) are never loaded at
# run time and more than double the size (2.4 GB with them, 0.9 GB without).
# pipefail: a library the first tar cannot read must stop the build, not
# leave it out of the archive.
(set -o pipefail; tar -C "$I" -cf - --exclude=.debug --exclude='*.a' lib | tar -C "$W" -xf -)
# Some superbuild libraries (LLVM, OpenVKL, OSPRay's modules, Embree, Mesa,
# libcatalyst) name the install's lib/ by its absolute path in their
# DT_RPATH, which the loader searches before LD_LIBRARY_PATH: from a staged
# copy they would still load their dependencies from Lustre. Point those
# paths at the copy itself, relative to each library ($ORIGIN). The new path
# is shorter, so chrpath can rewrite it in place.
# Only whole folder names count: <install>/lib64 is not in the copy.
n=0
while IFS= read -r -d '' f; do
    rp=$(chrpath -l "$f" 2>/dev/null | sed -n 's/^.*: R\(UN\)\{0,1\}PATH=//p')
    case ":$rp:" in *":$L:"* | *":$L/"*) ;; *) continue ;; esac
    rel=$(realpath --relative-to="$(dirname "$f")" "$W/lib")
    if [ "$rel" = . ]; then o="\$ORIGIN"; else o="\$ORIGIN/$rel"; fi
    new=":$rp:"
    new=${new//":$L:"/":$o:"}
    new=${new//":$L:"/":$o:"} # again: two in a row share a colon
    new=${new//":$L/"/":$o/"}
    new=${new#:}
    chrpath -r "${new%:}" "$f" >/dev/null
    n=$((n + 1))
done < <(find "$W/lib" -type f -name '*.so*' -print0)
left=$(find "$W/lib" -type f -name '*.so*' -exec chrpath -l {} + 2>/dev/null |
    sed 's/^.*: R\(UN\)\{0,1\}PATH=//' | tr ':' '\n' | awk -v L="$L" '$0 == L || index($0, L "/") == 1' | wc -l)
if [ "$left" != 0 ]; then
    echo "$left library path entries still name $L" >&2
    exit 1
fi
echo "Made the library path relative in $n libraries."
# Many reader nodes read the tarball at once: stripe it over 16 OSTs so the
# reads spread (lfs is absent off Lustre; the tar then lands unstriped).
lfs setstripe -c 16 -S 4M "$T.tmp" 2>/dev/null || true
tar -C "$W" -cf "$T.tmp" lib
(cd "$(dirname "$T")" && sha256sum "$(basename "$T.tmp")" | sed 's/\.tmp$//' > "$(basename "$T").sha256")
mv "$T.tmp" "$T"
echo "Wrote $T ($(du -h "$T" | cut -f1)) and $T.sha256:"
cat "$T.sha256"
