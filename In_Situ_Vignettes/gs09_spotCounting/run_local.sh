#!/bin/bash
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs09_spotCounting -- run on this machine
#
# On each rank count in RANKS: the simulation counts its spots in situ with
# gs09_catalyst.py every 100 steps (the `catalyst` variant), then runs again
# saving the whole grid every 500 steps, and pvbatch counts the spots in
# those files (gs09_posthoc.py, the `pvti` variant). gs09_validate.py checks
# the two counts agree, and that every rank count found the first one's spots.
#
#   GS_BIN=/path/to/gray-scott ./run_local.sh
#   GS_BIN=... RANKS="2" ./run_local.sh
#
# GS_BIN       the gray-scott you built (Miniapps/gray-scott/README.md);
#              Catalyst on, ENABLE_TIMERS=ON. Both variants run it
# GS_BIN_CATALYST
#              optional: a Catalyst build of its own, used before GS_BIN. It
#              runs in the environment of the MODULES.sh beside it, or of
#              GS_MODULES_CATALYST, as gs01's does
# CATALYST_LIB optional: ParaView's lib/catalyst; else GS_CATALYST_LIB_PATH
#              (a site install's MODULES.sh), else found from GS_BIN's build
# GS_PVBATCH   optional: pvbatch for the recount, from a ParaView that has
#              NumPy; else found from the ParaView GS_BIN was built with.
#              A MODULES.sh that sets either of these two wins over yours
# RANKS        rank counts (default: "1 2 4")
# GS_LAUNCHER  mpiexec (default), srun, or a command with {ranks}
# GS_PYTHON    Python 3 for the verdict (default: python3)
# GS_OUTPUT    where runs and verdicts go (default: output/ here); one sweep
#              at a time, by one user (a lock in it says whose)
# Extra arguments go to gs09_validate.py (e.g. --machine, --no-metrics).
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
# -E ignores the PYTHON* variables. Neither the launcher nor the verdict needs
# a package, and the launcher hands the variables on to the run.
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

# A Catalyst build of its own brings its own environment, which only its
# launches run in (a subshell), not the verdict (gs01's run_local.sh).
MODS="${GS_MODULES_CATALYST:-}"
if [ -z "$MODS" ] && [ -n "${GS_BIN_CATALYST:-}" ] &&
   [ -f "$(dirname "$GS_BIN_CATALYST")/MODULES.sh" ]; then
  MODS="$(dirname "$GS_BIN_CATALYST")/MODULES.sh"
fi
if [ -n "$MODS" ] && [ ! -f "$MODS" ]; then
  echo "ERROR: GS_MODULES_CATALYST=$MODS does not exist" >&2
  exit 2
fi

# The binary is settled here, before its MODULES.sh is loaded: a site's file
# can export the GS_BIN of its own install, which is not the one asked for.
# With neither variable set, that install is.
gs_bin=()
if [ -n "${GS_BIN_CATALYST:-${GS_BIN:-}}" ]; then
  gs_bin=(--gs-bin "${GS_BIN_CATALYST:-$GS_BIN}")
  [ -n "${GS_BIN_CATALYST:-}" ] && from=GS_BIN_CATALYST || from=GS_BIN
  echo "gray-scott: ${gs_bin[1]} ($from)"
fi

# The script counts with NumPy, which a ParaView can be built without: said
# here, not in a traceback on the first output step. The ParaView asked is
# the one that runs the script, found as the launcher finds it. Whatever else
# goes wrong here is left to the launch, which says it better.
without_numpy() { # <Python> <launcher>
  local pvpython said
  pvpython="$("$1" -E -c 'import os, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
import gs_vignette
lib = gs_vignette.catalyst_library_dir(os.path.abspath(os.path.expanduser(sys.argv[2])))
print(os.path.normpath(os.path.join(lib, "..", "..", "bin", "pvpython")))' \
    "$2" "${gs_bin[1]:-${GS_BIN_CATALYST:-${GS_BIN:-}}}" 2>/dev/null)" || return 0
  said="$(timeout 60 "$pvpython" -c "import numpy" 2>&1)" || true # set -e
  [[ "$said" != *"No module named 'numpy'"* ]] || echo "$pvpython"
}
# Loaded as for a launch: outside a function, where declare would be local.
# The modules can set a PYTHON or COMMON of their own, but not this name.
gs09_launcher=("$PYTHON" "$COMMON")
if [ -z "$MODS" ]; then
  missing="$(without_numpy "${gs09_launcher[@]}")"
else
  # shellcheck disable=SC1090
  missing="$(set +u; source "$MODS" >/dev/null 2>&1 && without_numpy "${gs09_launcher[@]}")"
fi
if [ -n "$missing" ]; then
  echo "ERROR: $missing has no NumPy, which gs09 counts with; build Gray-Scott" \
       "with a ParaView that has it (README.md, \"Traps\")" >&2
  exit 2
fi

failed=0
first=""
for ranks in $RANKS; do
  # Both runs on this rank count, then one verdict for both.
  args=()
  for variant in catalyst pvti; do
    run="$OUT/runs/${variant}_np${ranks}"
    launch=("$PYTHON" -E "$COMMON" --vignette-dir "$HERE" --variant "$variant"
      --ranks "$ranks" --work "$run" ${gs_bin[@]+"${gs_bin[@]}"})
    if [ -z "$MODS" ]; then
      "${launch[@]}"
    else
      # A MODULES.sh may read variables that are not set. Modules that fail,
      # in whatever way, or that stop this Python, are a refused launch (78).
      # shellcheck disable=SC1090
      (trap 'exit 78' EXIT; set +u; source "$MODS" &&
        "${launch[0]}" -E -c "import json" && exec "${launch[@]}")
    fi
    args+=(--run "$variant=$run" --sim-status "$variant=$?")
  done
  [ -n "$first" ] && args+=(--reference-run "catalyst=$OUT/runs/catalyst_np${first}")
  "$PYTHON" -E "$HERE/gs09_validate.py" --ranks "$ranks" "${args[@]}" \
    --output-dir "$OUT/np${ranks}" --testing-dir "$OUT/np${ranks}" "$@" || failed=1
  # Not one with a refused launch (78): its directory may hold an old run.
  [ -z "$first" ] && [[ "${args[*]} " != *"=78 "* ]] && first="$ranks"
done
exit $failed
