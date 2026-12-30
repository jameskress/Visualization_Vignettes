#!/bin/bash
# Run gray-scott with Catalyst in transit through AdiosCatalyst (#224): the
# simulation and AdiosReplay side by side, as two launches. The job scripts
# sites/*/run-adioscatalyst.sbat call it with their site's launch commands.
#
#   GS_EXE=<gray-scott> ADIOSCATALYST_DIR=<build-adioscatalyst.sh install> \
#   PARAVIEW_CATALYST_LIB=<paraview>/lib/catalyst \
#   SIM_LAUNCH="mpirun -n 4" REPLAY_LAUNCH="mpirun -n 2" \
#       run-adioscatalyst.sh <new run directory>
#
# Optional: GS_SETTINGS, CATALYST_SCRIPT and ADIOS_CONFIG replace the shipped
# settings-catalyst-adios.json, catalyst-extract-jpg.py and adioscatalyst.xml.
# Output, including simulation.log and replay.log, is in the run directory,
# which only you can open (chmod it to share a run).
set -e -o pipefail
RUN=${1:?usage: run-adioscatalyst.sh <new run directory>}
die() { echo "run-adioscatalyst.sh: $*" >&2; exit 1; }
for v in GS_EXE ADIOSCATALYST_DIR PARAVIEW_CATALYST_LIB SIM_LAUNCH REPLAY_LAUNCH; do
    [ -n "${!v:-}" ] || die "set $v (see the top of this script)"
done
GS=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SETTINGS=${GS_SETTINGS:-$GS/configs/miniapp-settings/settings-catalyst-adios.json}
SCRIPT=${CATALYST_SCRIPT:-$GS/configs/catalyst_scripts/catalyst-extract-jpg.py}
CONFIG=${ADIOS_CONFIG:-$GS/configs/adios2_configs/adioscatalyst.xml}
# Full paths: both programs start in the run directory.
EXE=$(realpath -e "$GS_EXE")
REPLAY=$(realpath -e "$ADIOSCATALYST_DIR/bin/AdiosReplay")
ADIOS_LIB=$(realpath -e "$ADIOSCATALYST_DIR/lib/catalyst")
PV_LIB=$(realpath -e "$PARAVIEW_CATALYST_LIB")

# A new directory, so no image or SST contact file is left from another run,
# and private: the Catalyst script runs from it.
mkdir -p "$(dirname "$RUN")"
mkdir -m 700 "$RUN" || die "$RUN must be a new directory"
cp "$SCRIPT" "$RUN/catalyst-script.py"
cp "$CONFIG" "$RUN/adioscatalyst.xml"
python3 - "$SETTINGS" "$RUN/settings.json" "$ADIOS_LIB" <<'EOF'
import json, sys

source, target, lib = sys.argv[1:]
with open(source) as f:
    settings = json.load(f)
settings.update(
    output_type="catalyst_insitu",
    catalyst_implementation="adios",
    catalyst_lib_path=lib,
    catalyst_script_path="catalyst-script.py",
    adios_config="adioscatalyst.xml",
    output_file_name="gs-stream",
)
with open(target, "w") as f:
    json.dump(settings, f, indent=4)
EOF
cd "$RUN"

# If this script is stopped, so are both programs.
trap 'kill $(jobs -p) 2>/dev/null || true' EXIT
# Bash runs that for TERM and HUP, but not for an INT that only it gets.
trap 'exit 130' INT
# The launch commands are split into words on purpose.
# shellcheck disable=SC2086
$SIM_LAUNCH "$EXE" --settings-file=settings.json > simulation.log 2>&1 &
SIM=$!
# shellcheck disable=SC2086
CATALYST_IMPLEMENTATION_NAME=paraview CATALYST_IMPLEMENTATION_PATHS=$PV_LIB \
    $REPLAY_LAUNCH "$REPLAY" adioscatalyst.xml gs-stream > replay.log 2>&1 &
REP=$!
# If the first to end failed, stop the other: it would wait for its peer until
# the job's time limit. Not wait -n: Bash 4.4 and 5.1, on the clusters, miss a
# program that a signal ended before the call.
running() { kill -0 "$1" 2>/dev/null; }
while running "$SIM" && running "$REP"; do sleep 1; done
stop() {
    echo "One program failed; stopping the other." >&2
    kill "$1" 2>/dev/null || true
}
# Wait once for each: in POSIX mode Bash forgets a status that wait gave.
SIM_RC=0; REP_RC=0
if running "$SIM"; then
    wait "$REP" || { REP_RC=$?; stop "$SIM"; }
    wait "$SIM" || SIM_RC=$?
else
    wait "$SIM" || { SIM_RC=$?; stop "$REP"; }
    wait "$REP" || REP_RC=$?
fi
trap - EXIT
echo "simulation status $SIM_RC, AdiosReplay status $REP_RC, output in $PWD"
[ "$SIM_RC" -eq 0 ] && [ "$REP_RC" -eq 0 ]
