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
# CATALYST_LIB optional: ParaView's lib/catalyst; else GS_CATALYST_LIB_PATH
#              (a site install's MODULES.sh), else found from GS_BIN's build
# GS_PVBATCH   optional: pvbatch; found from the ParaView GS_BIN was built with.
#              In a site .sbat, a MODULES.sh that sets either of these two
#              wins over yours: they must be the ParaView of its build
# RANKS        rank counts (default: "1 2 4")
# GS_LAUNCHER  mpiexec (default), srun, or a command with {ranks}
# GS_PYTHON    Python 3 with Pillow for the verdict (default: python3)
# GS_OUTPUT    where runs and verdicts go (default: output/ here); one sweep
#              at a time, by one user (a lock in it says whose)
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
# A ParaView module can point PYTHONPATH at the library of ParaView's own
# Python, with which a Python of another version stops ("SRE module mismatch").
# So when this one cannot load what the verdict needs, it gets -E, which
# ignores the PYTHON* variables. The launcher always gets -E: it needs no
# package, and hands the variables on to the run.
CHECK=("$PYTHON")
"$PYTHON" -c "import json; from PIL import Image" 2>/dev/null || CHECK+=(-E)
if ! "${CHECK[@]}" -c "import json; from PIL import Image" 2>/dev/null; then
  echo "ERROR: $PYTHON has no Pillow; set GS_PYTHON to a Python 3 that does" >&2
  exit 2
fi
if ! "$PYTHON" -E -c "import json"; then
  echo "ERROR: $PYTHON does not start with -E; set GS_PYTHON to a Python 3 that does" >&2
  exit 2
fi

# One sweep per output directory at a time. The launcher keeps a run
# directory only while its own launch is alive, so a second sweep into the
# same directory could replace a run this sweep has finished but not yet
# judged. mkdir is atomic on every file system, unlike flock. The lock is
# for one user's sweeps: a lock is only ever broken by the user who made
# it, so a GS_OUTPUT shared between users waits for the owner to clear it.
LOCK="$OUT/.run_local.lock"
mkdir -p "$OUT"
if ! mkdir "$LOCK" 2>/dev/null; then
  owner="$(cat "$LOCK/owner" 2>/dev/null || true)"
  read -r o_host o_pid o_user _ <<< "$owner"
  # Stale only when the owner's process is known to be gone: a sweep of
  # this user on this host. A user always sees their own processes (another
  # user's can be hidden: kill -0 fails with EPERM, ps under hidepid), and
  # a lock with no user or a PID that is not a number is left alone. Only
  # ps's "no such process" (exit 1) means gone; ps failing to run does not.
  ps_status=0
  [[ "${o_pid:-}" =~ ^[0-9]+$ ]] && { ps -p "$o_pid" >/dev/null 2>&1 || ps_status=$?; }
  if [ "${o_host:-}" = "$(hostname)" ] && [ "${o_user:-}" = "$(id -un)" ] &&
     [[ "${o_pid:-}" =~ ^[0-9]+$ ]] && [ "$ps_status" -eq 1 ]; then
    # Left by a sweep on this host that is no longer running. Break it
    # under a second lock, and only if it is still that sweep's: two sweeps
    # that both found it stale must not both go on, and neither may remove
    # a lock the other has just taken.
    if mkdir "$LOCK.break" 2>/dev/null; then
      if [ "$(cat "$LOCK/owner" 2>/dev/null || true)" = "$owner" ]; then
        rm -rf "$LOCK"
      fi
      mkdir "$LOCK" 2>/dev/null
      took=$?
      rmdir "$LOCK.break"
    else
      took=1
    fi
  else
    took=1
  fi
  if [ "$took" -ne 0 ]; then
    echo "ERROR: $OUT is in use by another run_local.sh (${owner:-owner unknown});" \
         "wait, set GS_OUTPUT, or remove $LOCK (and $LOCK.break) if that sweep is gone" >&2
    exit 2
  fi
fi
echo "$(hostname) $$ $(id -un)" > "$LOCK/owner"
trap 'rm -rf "$LOCK"' EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

failed=0
first=""
for ranks in $RANKS; do
  # Both ways on this rank count, then one verdict for both.
  args=()
  for variant in pvti catalyst; do
    run="$OUT/runs/${variant}_np${ranks}"
    "$PYTHON" -E "$COMMON" --vignette-dir "$HERE" --variant "$variant" \
      --ranks "$ranks" --work "$run"
    args+=(--run "$variant=$run" --sim-status "$variant=$?")
    [ -n "$first" ] && args+=(--reference-run "$variant=$OUT/runs/${variant}_np${first}")
  done
  "${CHECK[@]}" "$HERE/gs02_validate.py" --ranks "$ranks" "${args[@]}" \
    --output-dir "$OUT/np${ranks}" --testing-dir "$OUT/np${ranks}" "$@" || failed=1
  # Not one with a refused launch (78): its directory may hold an old run.
  [ -z "$first" ] && [[ "${args[*]} " != *"=78 "* ]] && first="$ranks"
done
exit $failed
