#!/bin/bash

# Run from the results directory. Reduces each run's newest perf/ run
# directory again (for a run whose in-job reduction failed).
REDUCE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../2026-WOIV-scripts/reduce_timers.py"

# Array to keep track of failures
FAILED_RUNS=()

# --- HELPER FUNCTION ---
# Checks if the directory exists, runs the python script,
# and records a failure if the script crashes or errors out.
run_reduction() {
    local DIR="$1"
    local OUT="$2"

    # Never leave an earlier summary where this reduction fails.
    rm -f "$OUT"
    if [ ! -d "$DIR" ]; then
        echo "Skipping: Directory not found -> $DIR"
        FAILED_RUNS+=("$DIR (Directory not found)")
        return
    fi
    # One attempt only: the newest run directory under perf/.
    local RUN="" D
    for D in "$DIR"/*/; do
        [ -d "$D" ] || continue
        if [ -z "$RUN" ] || [ "$D" -nt "$RUN" ]; then RUN=$D; fi
    done
    if [ -z "$RUN" ]; then
        echo "Skipping: no run directory in $DIR"
        FAILED_RUNS+=("$DIR (No run directory)")
        return
    fi

    # Run the script. If it fails (returns non-zero), the 'else' block triggers.
    if python "$REDUCE" --complete "$RUN" "$OUT"; then
        echo "Success: $DIR"
    else
        echo "FAILED: Error processing -> $DIR"
        FAILED_RUNS+=("$DIR (Processing failed)")
    fi
}

# Every Paper 2 run there is, repeats (_r01, ...) included:
# paper2_strong_N0256_baseline_r01 -> summary_strong_N0256_baseline_r01.csv
FOUND=0
for RUN_DIR in paper2_strong_* paper2_weak_* paper2_transit_*; do
    [ -d "$RUN_DIR" ] || continue
    FOUND=$((FOUND + 1))
    OUT="summary_${RUN_DIR#paper2_}.csv"
    # The extra run of --counters is slowed by perf and Darshan's tracing: it
    # is not one of the timed repeats, whose median the plots show.
    # Settings that cannot be read do not say, so that run is a failure.
    COUNTERS=False
    if [ -e "$RUN_DIR/settings.json" ] && ! COUNTERS=$(python -c \
        'import json, sys; print(bool(json.load(open(sys.argv[1])).get("counters")))' \
        "$RUN_DIR/settings.json" 2>/dev/null); then
        echo "FAILED: cannot read $RUN_DIR/settings.json"
        FAILED_RUNS+=("$RUN_DIR (settings.json cannot be read)")
        rm -f "$OUT"
        continue
    fi
    if [ "$COUNTERS" = True ]; then
        echo "Not a timed repeat (counters): $RUN_DIR"
        rm -f "$OUT"
        continue
    fi
    run_reduction "$RUN_DIR/perf" "$OUT"
done
if [ "$FOUND" -eq 0 ]; then
    echo "No paper2_* run directories here; run this from the results directory."
    exit 1
fi

# --- SUMMARY REPORT ---
echo -e "\n================================================"
echo "All reduction tasks complete."

# Check if the FAILED_RUNS array is empty
if [ ${#FAILED_RUNS[@]} -eq 0 ]; then
    echo "🎉 All runs processed successfully!"
    exit 0
else
    echo "⚠️  The following runs FAILED or were SKIPPED:"
    for failed in "${FAILED_RUNS[@]}"; do
        echo "  - $failed"
    done
    exit 1 # Exit with an error code so you know the overall job had issues
fi
