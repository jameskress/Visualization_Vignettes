# shellcheck shell=bash
# Disk sizing for a sweep feeder (#198), sourced by it:
#
#   . "$REPO/Miniapps/gray-scott/sites/shaheen/large-runs/feed_sizes.sh"
#
# Replaces the feeder's need_of and files_of, which reserved space from a
# table of name patterns (20 TiB for every hero data run; the hero3072 in
# transit ADIOS2 data runs need 24 TiB and died at the quota). Each value now
# comes from run_sizes.tsv, which generate_experiments.py writes beside the
# generated scripts (or alone, with --sizes-only), computed from each run's
# settings: grid, output steps, backend, one file per rank per step for
# Catalyst and Ascent data. sites/shaheen/README.md, "Disk sizing".
#
#   need_of <script>       TiB the run needs at most, rounded up
#   files_of <script>      files the run creates at most
#   size_refused <script>  true when the generator found the run cannot fit
#                          the quota less the checkpoints held (fits "no")
#
# The manifest is looked up beside each script, so generated_scripts/ and
# generated_scripts_flash/ each read their own. A run with no row (no
# manifest, or one from another generation) is unknown, not small: need_of
# and files_of then print FEED_UNKNOWN_TIB and FEED_UNKNOWN_FILES (default:
# the whole quota), so the run is never submitted and a queued one holds the
# feed, with a line on stderr saying which script.

FEED_UNKNOWN_TIB=${FEED_UNKNOWN_TIB:-31}
FEED_UNKNOWN_FILES=${FEED_UNKNOWN_FILES:-2000000}

# The run's "bytes files fits" from the run_sizes.tsv beside its script.
# Columns are found by name, so columns added later do not move them.
_feed_size_row() {
    local script=$1 tsv id
    tsv="$(dirname "$script")/run_sizes.tsv"
    id=$(basename "$script" .sbat)
    [ -r "$tsv" ] || return 1
    awk -F'\t' -v id="$id" '
        NR == 1 { for (i = 1; i <= NF; i++) col[$i] = i; next }
        $1 == id { print $col["bytes"], $col["files"], $col["fits"]; found = 1; exit }
        END { exit !found }' "$tsv"
}

need_of() {
    local row
    if row=$(_feed_size_row "$1"); then
        awk -v b="${row%% *}" 'BEGIN { t = b / 1099511627776; n = int(t); if (n < t) n++; print n }'
    else
        echo "$(date +%FT%T) no run_sizes.tsv row for $1; counting it as ${FEED_UNKNOWN_TIB} TiB" >&2
        echo "$FEED_UNKNOWN_TIB"
    fi
}

files_of() {
    local row files
    if row=$(_feed_size_row "$1"); then
        files=${row#* }
        echo "${files%% *}"
    else
        echo "$(date +%FT%T) no run_sizes.tsv row for $1; counting it as ${FEED_UNKNOWN_FILES} files" >&2
        echo "$FEED_UNKNOWN_FILES"
    fi
}

size_refused() {
    local row
    row=$(_feed_size_row "$1") || return 1
    [ "${row##* }" = no ]
}
