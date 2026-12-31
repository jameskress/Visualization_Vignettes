#!/bin/bash
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs12_hybridReduceThenPostHoc -- run on this machine
#
# On each rank count in RANKS: the simulation saves a surface and a slice in
# situ every 100 steps (gs12_catalyst.py), then pvbatch draws from them twice,
# in two looks (gs12_posthoc.py). A second run of the simulation draws the
# first look in situ (gs12_insitu.py), and gs12_validate.py checks the two
# pictures are the same.
#
#   GS_BIN=/path/to/gray-scott ./run_local.sh
#   GS_BIN=... RANKS="2" ./run_local.sh
#
# GS_BIN       the gray-scott you built (Miniapps/gray-scott/README.md);
#              Catalyst on, ENABLE_TIMERS=ON. Both runs use it
# GS_BIN_CATALYST
#              optional: a Catalyst build of its own, used before GS_BIN. It
#              runs in the environment of the MODULES.sh beside it, or of
#              GS_MODULES_CATALYST, as gs01's does
# CATALYST_LIB optional: ParaView's lib/catalyst; else GS_CATALYST_LIB_PATH
#              (a site install's MODULES.sh), else found from GS_BIN's build
# GS_PVBATCH   optional: pvbatch for the pictures; found from the ParaView
#              GS_BIN was built with
#              A MODULES.sh that sets either of these two wins over yours:
#              they must be the ParaView of the build it belongs to
# RANKS        rank counts (default: "1 2 4")
# GS_LAUNCHER  mpiexec (default), srun, or a command with {ranks}
# GS_PYTHON    Python 3 with Pillow, for the verdict (default: python3)
# GS_OUTPUT    where runs and verdicts go (default: output/ here); one sweep
#              at a time, by one user (a lock in it says whose)
# Extra arguments go to gs12_validate.py (e.g. --machine, --no-metrics).
#
set -uo pipefail

# One OpenMP thread per rank unless you say otherwise; gs01's README has the
# measurement behind this.
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"

HERE="$(cd "$(dirname "$0")" && pwd)"
COMMON="$HERE/../common/gs_vignette.py"
RANKS="${RANKS:-1 2 4}"
if [ -z "${RANKS//[[:space:]]/}" ]; then
  echo "ERROR: RANKS holds no rank count" >&2
  exit 2
fi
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

# The shared launcher, for one run directory and in the build's environment.
launch() {
  local ranks="$1" run="$2"
  shift 2
  local launch=("$PYTHON" -E "$COMMON" --vignette-dir "$HERE" --variant catalyst
    --ranks "$ranks" --work "$run" ${gs_bin[@]+"${gs_bin[@]}"} "$@")
  if [ -z "$MODS" ]; then
    "${launch[@]}"
  else
    # A MODULES.sh may read variables that are not set. Modules that fail,
    # in whatever way, or that stop this Python, are a refused launch (78).
    # shellcheck disable=SC1090
    (trap 'exit 78' EXIT; set +u; source "$MODS" &&
      "${launch[0]}" -E -c "import json" && exec "${launch[@]}")
  fi
}

# As JSON: the path may hold a character that JSON escapes.
insitu_script="$("$PYTHON" -E -c 'import json, sys; print(json.dumps(sys.argv[1]))' \
  "$HERE/gs12_insitu.py")"

failed=0
first=""
for ranks in $RANKS; do
  run="$OUT/runs/catalyst_np${ranks}"
  launch "$ranks" "$run" --needs-pvbatch
  status=$?
  insitu="$OUT/runs/insitu_np${ranks}"
  args=(--run "catalyst=$run" --sim-status "catalyst=$status" --insitu-run "$insitu")
  # Two pictures from the one run. This is all that another look costs.
  if [ "$status" -eq 0 ]; then
    for look in same cutaway; do
      launch "$ranks" "$run" --posthoc-look "$look"
      args+=(--look-status "$look=$?")
    done
  fi
  # The same simulation again, drawing in situ: the picture to compare with.
  # Not after a refused launch: there is nothing to compare, and the last
  # sweep's run is kept, as the first one's is.
  insitu_status=78
  if [ "$status" -ne 78 ]; then
    launch "$ranks" "$insitu" --set "catalyst_script_path=$insitu_script"
    insitu_status=$?
  fi
  args+=("--insitu-status=$insitu_status")
  [ -n "$first" ] && args+=(--reference-run "catalyst=$OUT/runs/catalyst_np${first}")
  "${CHECK[@]}" "$HERE/gs12_validate.py" --ranks "$ranks" "${args[@]}" \
    --output-dir "$OUT/np${ranks}" --testing-dir "$OUT/np${ranks}" "$@" || failed=1
  # Not one with a refused launch (78): its directory may hold an old run.
  [ -z "$first" ] && [[ "${args[*]} " != *"=78 "* ]] && first="$ranks"
done
exit $failed
