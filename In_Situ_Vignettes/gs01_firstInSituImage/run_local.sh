#!/bin/bash
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs01_firstInSituImage -- run on this machine
#
# Runs the Gray-Scott miniapp with Ascent and with ParaView Catalyst on each
# rank count in RANKS, then judges the runs of each rank count with one call
# of gs01_validate.py. Every rank count after the first is checked against the
# first one's final pictures. Verdicts go to output/np<ranks>/.
#
#   GS_BIN=/path/to/gray-scott ./run_local.sh
#   GS_BIN=... VARIANTS=catalyst RANKS="1 4" ./run_local.sh
#
# GS_BIN       the gray-scott you built (Miniapps/gray-scott/README.md);
#              Ascent and Catalyst on, ENABLE_TIMERS=ON
# CATALYST_LIB optional: ParaView's lib/catalyst; found from GS_BIN's build
# VARIANTS     ascent catalyst (default: both)
# RANKS        rank counts (default: "1 2 4")
# GS_LAUNCHER  mpiexec (default), srun, or a command with {ranks}
# GS_PYTHON    Python 3 with Pillow for the verdict (default: python3)
# Extra arguments go to gs01_validate.py (e.g. --machine, --no-metrics).
#
set -uo pipefail

# One OpenMP thread per rank unless you say otherwise. Ascent (through
# Viskores) and ParaView start one thread per core they can see, on every
# rank: on a 64-core workstation, 4 ranks of Ascent took 13.4 s per picture
# with the default and 0.1 s with one thread each (6 Dec 2026). On a
# cluster, give each rank --cpus-per-task cores and set OMP_NUM_THREADS to
# match.
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"

HERE="$(cd "$(dirname "$0")" && pwd)"
COMMON="$HERE/../common/gs_vignette.py"
VARIANTS="${VARIANTS:-ascent catalyst}"
RANKS="${RANKS:-1 2 4}"
OUT="${GS_OUTPUT:-$HERE/output}"
# The verdict needs Python 3 with Pillow (as the harness does). A site's
# module set can leave a bare system python3 on PATH; set GS_PYTHON to one
# that has Pillow.
PYTHON="${GS_PYTHON:-python3}"
if ! "$PYTHON" -c "import PIL" 2>/dev/null; then
  echo "ERROR: $PYTHON has no Pillow; set GS_PYTHON to a Python 3 that does" >&2
  exit 2
fi

failed=0
first=""
for ranks in $RANKS; do
  # Every variant on this rank count, then one verdict for all of them.
  args=()
  for variant in $VARIANTS; do
    run="$OUT/runs/${variant}_np${ranks}"
    "$PYTHON" "$COMMON" --vignette-dir "$HERE" --variant "$variant" \
      --ranks "$ranks" --work "$run"
    args+=(--run "$variant=$run" --sim-status "$variant=$?")
    [ -n "$first" ] && args+=(--reference-run "$variant=$OUT/runs/${variant}_np${first}")
  done
  "$PYTHON" "$HERE/gs01_validate.py" --ranks "$ranks" "${args[@]}" \
    --output-dir "$OUT/np${ranks}" --testing-dir "$OUT/np${ranks}" "$@" || failed=1
  [ -z "$first" ] && first="$ranks"
done
exit $failed
