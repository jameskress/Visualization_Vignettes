#!/bin/bash
# Record one tagged run of both suites on this machine, the way the history expects:
# every gate, REPEAT records per vignette, ex11 of VisIt under Xvfb.
#
#   export PARAVIEW_PATH=/path/to/paraview/bin VISIT_PATH=/path/to/visit/bin
#   Testing/record_local_run.sh KW61316-2026-10-21 [machine_name]
#   REPEAT=5 Testing/record_local_run.sh ...    runs per vignette (default 3)
#
# Run it from a plain terminal on an otherwise idle machine: anything that keeps
# the display GPU busy (a VNC client, an Electron app streaming a chat, a long
# Omniverse session) adds seconds of GLX context creation to every pvbatch and
# the record is then a record of that, not of the machine (21 Oct 2026, section
# 4 of RUNBOOK.md). A record with the same run id is removed first, so re-running
# replaces it.
set -u
RUN_ID=${1:?run id, e.g. KW61316-2026-10-21}
MACHINE=${2:-$(hostname)}
# Three runs of each vignette, so one disturbed run is outvoted and the
# dashboard has a spread to test a difference against.
REPEAT=${REPEAT-3}   # unset: 3; set but empty is refused below
# Checked here, before the old record with this id is removed below: a value
# test_suite.py rejects would otherwise delete the run and record nothing.
case "$REPEAT" in
    '' | *[!0-9]*) echo "REPEAT must be a positive integer, got '$REPEAT'"; exit 2 ;;
esac
if [ $((10#$REPEAT)) -lt 1 ]; then echo "REPEAT must be a positive integer, got '$REPEAT'"; exit 2; fi
: "${PARAVIEW_PATH:?set PARAVIEW_PATH to the ParaView bin directory}"
: "${VISIT_PATH:?set VISIT_PATH to the VisIt bin directory}"
PV_VERSION=$("$PARAVIEW_PATH/pvbatch" --version 2>/dev/null | awk '{print $NF}')
VISIT_VERSION=$("$VISIT_PATH/visit" -version 2>&1 | grep -o '[0-9]\+\.[0-9]\+\.[0-9]\+' | head -1)   # "The current version of VisIt is 3.4.2."
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" || exit 1
echo "machine=$MACHINE run_id=$RUN_ID repeat=$REPEAT paraview=$PV_VERSION visit=$VISIT_VERSION load=$(cut -d' ' -f1-3 /proc/loadavg)"
python3 manage_metrics.py --remove-run "$RUN_ID" -y >/dev/null 2>&1 && echo "removed an earlier record with this id"
echo "=== ParaView $(date)"
# The ex11 call below merges into this run's summary report (--merge-summary);
# it merges only into a report carrying this run's token, set once, here.
VV_SUMMARY_RUN="${SLURM_JOB_ID:-${GITHUB_RUN_ID:-local}}-$(date +%s)-$$"
export VV_SUMMARY_RUN
# A suite that stops before writing its summary must not leave the previous
# run's summary to be read below as this run's.
rm -f "ParaView_${MACHINE}_summary_report.json" "VisIt_${MACHINE}_summary_report.json"
python3 test_suite.py ../ --test_type ParaView --paraview_version "$PV_VERSION" --machine_name "$MACHINE" --run-id "$RUN_ID" --repeat "$REPEAT" --timeout 1800 > "record_${RUN_ID}_paraview.log" 2>&1
pv_exit=$?   # read at once: the next command replaces it
echo "ParaView exit=$pv_exit"
echo "=== VisIt $(date)"
python3 test_suite.py ../ --test_type VisIt --visit_version "$VISIT_VERSION" --machine_name "$MACHINE" --run-id "$RUN_ID" --repeat "$REPEAT" --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800 > "record_${RUN_ID}_visit.log" 2>&1
visit_exit=$?
echo "VisIt exit=$visit_exit"
XVFB_SCREEN=1024x1024x24 ../Scripts/run_with_display.sh python3 test_suite.py --merge-summary ../ --test_type VisIt --visit_version "$VISIT_VERSION" --machine_name "$MACHINE" --run-id "$RUN_ID" --repeat "$REPEAT" --test_number 11 --timeout 1800 > "record_${RUN_ID}_visit_ex11.log" 2>&1
ex11_exit=$?
echo "VisIt ex11 exit=$ex11_exit"
report_missing=0
for t in ParaView VisIt; do
    python3 - "$t" "$MACHINE" <<'PY' || report_missing=1
import json, os, sys
t, m = sys.argv[1], sys.argv[2]
try:
    with open("%s_%s_summary_report.json" % (t, m)) as handle:
        d = json.load(handle)
except FileNotFoundError:
    d = {}
if d.get("summary_run") != os.environ["VV_SUMMARY_RUN"]:
    print("%s: no summary report from this run: the suite stopped before writing one (see the record_*.log files)" % t)
    sys.exit(1)
if d.get("merge_not_done"):
    print("%s: INCOMPLETE, an earlier call's results are missing from the report: %s" % (t, d["merge_not_done"]))
bad = [k for k, v in d["test_results"].items() if not (v["run_succeeded"] and v["image_comparison_passed"] and v["text_comparison_passed"] and v["numeric_comparison_passed"] and v["csv_comparison_passed"])]
flags = [(list(p)[0], round(p[list(p)[0]]["percent_change"])) for p in (d.get("significant_performance_changes") or [])]
slow = [list(e)[0] for e in (d.get("slow_storage") or [])]
unprobed = d.get("storage_probe_unavailable") or []
print("%s: %d vignettes, gates failing on %s, performance flags %s, slow storage before %s, storage not probed for %d" % (t, len(d["test_results"]), bad or "none", flags or "none", slow or "none", len(unprobed)))
sys.exit(1 if d.get("merge_not_done") else 0)
PY
done
echo "=== done $(date). Review the lines above, then commit the performance_metrics_${MACHINE}.json files."
# Non-zero when any suite call failed or a report is missing or incomplete, so a caller sees it.
for code in "$pv_exit" "$visit_exit" "$ex11_exit" "$report_missing"; do
    [ "$code" -eq 0 ] || exit "$code"
done
