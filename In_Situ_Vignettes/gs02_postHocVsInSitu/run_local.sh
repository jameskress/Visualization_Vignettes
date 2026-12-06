#!/bin/bash
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs02_postHocVsInSitu -- run on this machine
#
# On each rank count in RANKS: the post hoc way (the simulation writes .pvti
# files, then pvbatch draws from them), then the in situ way (Catalyst draws
# inside the simulation). gs02_validate.py judges each run, compares the two
# final pictures and prints what each way cost. Every run after the first
# rank count is also checked against the first rank count's final picture.
#
#   GS_BIN=/path/to/gray-scott ./run_local.sh
#   GS_BIN=... RANKS="2" ./run_local.sh
#
# GS_BIN       the gray-scott you built (Miniapps/gray-scott/README.md);
#              Catalyst on, ENABLE_TIMERS=ON
# CATALYST_LIB optional: ParaView's lib/catalyst; found from GS_BIN's build
# GS_PVBATCH   optional: pvbatch; found from the ParaView GS_BIN was built with
# RANKS        rank counts (default: "1 2 4")
# GS_LAUNCHER  mpiexec (default), srun, or a command with {ranks}
# GS_PYTHON    Python 3 with Pillow for the verdict (default: python3)
# Extra arguments go to gs02_validate.py (e.g. --machine, --no-metrics).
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
if ! "$PYTHON" -c "import PIL" 2>/dev/null; then
  echo "ERROR: $PYTHON has no Pillow; set GS_PYTHON to a Python 3 that does" >&2
  exit 2
fi

failed=0
first=""
for ranks in $RANKS; do
  for variant in pvti catalyst; do
    run="$OUT/runs/${variant}_np${ranks}"
    "$PYTHON" "$COMMON" --vignette-dir "$HERE" --variant "$variant" \
      --ranks "$ranks" --work "$run"
    status=$?
    extra=()
    [ -n "$first" ] && extra+=(--reference-run "$OUT/runs/${variant}_np${first}")
    [ "$variant" = catalyst ] && extra+=(--posthoc-run "$OUT/runs/pvti_np${ranks}")
    "$PYTHON" "$HERE/gs02_validate.py" --variant "$variant" --run-dir "$run" \
      --sim-status "$status" --ranks "$ranks" \
      --output-dir "$OUT/${variant}_np${ranks}" \
      --testing-dir "$OUT/${variant}_np${ranks}" ${extra[@]+"${extra[@]}"} "$@" || failed=1
  done
  [ -z "$first" ] && first="$ranks"
done
exit $failed
