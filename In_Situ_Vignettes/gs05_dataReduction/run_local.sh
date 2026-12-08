#!/bin/bash
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs05_dataReduction -- run on this machine
#
# On each rank count in RANKS, the simulation saves a slice every 100 steps
# with Ascent, then with ParaView Catalyst, and one call of gs05_validate.py
# reads both slices back and judges them: each against the first rank count's,
# and the two libraries against each other. Verdicts go to output/np<ranks>/.
#
#   GS_BIN=/path/to/gray-scott ./run_local.sh
#   GS_BIN=... RANKS="2" ./run_local.sh
#
# GS_BIN       the gray-scott you built (Miniapps/gray-scott/README.md);
#              Ascent and Catalyst on, ENABLE_TIMERS=ON
# GS_BIN_ASCENT, GS_BIN_CATALYST
#              optional: one build per backend, used before GS_BIN, where
#              the two cannot share a process (Shaheen, Ibex). Each launch runs in
#              its build's environment: GS_MODULES_ASCENT or
#              GS_MODULES_CATALYST, else a MODULES.sh beside that binary.
# CATALYST_LIB optional: ParaView's lib/catalyst; else GS_CATALYST_LIB_PATH
#              (a site install's MODULES.sh), else found from GS_BIN's build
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
  # Both libraries on this rank count, then one verdict for both.
  args=()
  for variant in ascent catalyst; do
    run="$OUT/runs/${variant}_np${ranks}"
    launch=("$PYTHON" "$COMMON" --vignette-dir "$HERE" --variant "$variant"
      --ranks "$ranks" --work "$run")
    # A build of this backend alone brings its own environment, which only
    # this launch runs in (a subshell), so one backend's modules never reach
    # the other's binary.
    bin_var="GS_BIN_${variant^^}" mod_var="GS_MODULES_${variant^^}"
    mods="${!mod_var:-}"
    if [ -z "$mods" ] && [ -n "${!bin_var:-}" ] &&
       [ -f "$(dirname "${!bin_var}")/MODULES.sh" ]; then
      mods="$(dirname "${!bin_var}")/MODULES.sh"
    fi
    if [ -z "$mods" ]; then
      "${launch[@]}"
    elif [ -f "$mods" ]; then
      # shellcheck disable=SC1090
      (source "$mods" && exec "${launch[@]}")
    else
      echo "ERROR: $mod_var=$mods does not exist" >&2
      exit 2
    fi
    args+=(--run "$variant=$run" --sim-status "$variant=$?")
    [ -n "$first" ] && args+=(--reference-run "$variant=$OUT/runs/${variant}_np${first}")
  done
  "$PYTHON" "$HERE/gs05_validate.py" --ranks "$ranks" "${args[@]}" \
    --output-dir "$OUT/np${ranks}" --testing-dir "$OUT/np${ranks}" "$@" || failed=1
  [ -z "$first" ] && first="$ranks"
done
exit $failed
