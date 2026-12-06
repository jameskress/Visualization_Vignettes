#!/bin/bash
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs05_dataReduction -- run on this machine
#
# On each rank count in RANKS, the simulation saves a slice every 100 steps
# with Ascent, then with ParaView Catalyst, and gs05_validate.py reads each
# slice back and judges it. The Catalyst slice is compared with Ascent's on
# the same rank count, and every run with the first rank count's.
#
#   GS_BIN=/path/to/gray-scott ./run_local.sh
#   GS_BIN=... RANKS="2" ./run_local.sh
#
# GS_BIN       the gray-scott you built (Miniapps/gray-scott/README.md);
#              Ascent and Catalyst on, ENABLE_TIMERS=ON
# CATALYST_LIB optional: ParaView's lib/catalyst; found from GS_BIN's build
# RANKS        rank counts (default: "1 2 4")
# GS_LAUNCHER  mpiexec (default), srun, or a command with {ranks}
# GS_PYTHON    Python 3 with Pillow and h5py for the verdict (default: python3)
# Extra arguments go to gs05_validate.py (e.g. --machine, --no-metrics).
#
set -uo pipefail

# One OpenMP thread per rank unless you say otherwise; gs01's README has the
# measurement behind this.
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"

HERE="$(cd "$(dirname "$0")" && pwd)"
COMMON="$HERE/../common/gs_vignette.py"
RANKS="${RANKS:-1 2 4}"
OUT="${GS_OUTPUT:-$HERE/output}"
PYTHON="${GS_PYTHON:-python3}"
if ! "$PYTHON" -c "import PIL, h5py" 2>/dev/null; then
  echo "ERROR: $PYTHON lacks Pillow or h5py; set GS_PYTHON to a Python 3 with both" >&2
  exit 2
fi

failed=0
first=""
for ranks in $RANKS; do
  for variant in ascent catalyst; do
    run="$OUT/runs/${variant}_np${ranks}"
    "$PYTHON" "$COMMON" --vignette-dir "$HERE" --variant "$variant" \
      --ranks "$ranks" --work "$run"
    status=$?
    extra=()
    [ -n "$first" ] && extra+=(--reference-run "$OUT/runs/${variant}_np${first}")
    [ "$variant" = catalyst ] && extra+=(--other-backend-run "$OUT/runs/ascent_np${ranks}")
    "$PYTHON" "$HERE/gs05_validate.py" --variant "$variant" --run-dir "$run" \
      --sim-status "$status" --ranks "$ranks" \
      --output-dir "$OUT/${variant}_np${ranks}" \
      --testing-dir "$OUT/${variant}_np${ranks}" ${extra[@]+"${extra[@]}"} "$@" || failed=1
  done
  [ -z "$first" ] && first="$ranks"
done
exit $failed
