#!/bin/bash
# perf stat around one rank, for the --counters repeat only (#254; never on
# a timed repeat). Usage, in an srun line: perf_rank_wrap.sh <program> [args]
#
# Counts user-mode core events for the whole process (perf_event_paranoid=2
# allows these without root; uncore and system-wide events are refused):
# cycles and instructions (IPC, effective clock with task-clock), L1D fills
# from DRAM (x 64 B: a DRAM traffic proxy, not bandwidth), retired SSE/AVX
# FP operations and L2 misses. Measured on 8 Dec 2026 (8 + 4 nodes, 3
# repeats): simulation step 0.997x and in transit reader step 1.011x the
# medians without it; inline Catalyst execute 1.05x, inside the spread.
#
# One small file per rank goes to node-local /tmp, never to Lustre (one per
# rank there is 262k files at 4096 nodes); the job tars each node's files
# into $TEL/counters/ after the run. Without perf the program runs as is.
# The directory is private (700) and used only if it is this user's own
# directory, not a symlink: another job may have made the path first. If
# not, the program runs without counters.
d=/tmp/gs-counters-${SLURM_JOB_ID:-0}
mkdir -m 700 "$d" 2>/dev/null || { [ -d "$d" ] && [ ! -L "$d" ] && [ -O "$d" ]; } || exec "$@"
command -v perf >/dev/null 2>&1 || exec "$@"
prog=${1##*/}
# LC_NUMERIC=C: perf stat -x, prints numbers in the job's locale, and a
# comma decimal would split the value column. LC_ALL would override it, so
# a set LC_ALL moves to LANG (the program's other categories keep it).
if [ -n "${LC_ALL:-}" ]; then
  export LANG=$LC_ALL
  unset LC_ALL
fi
LC_NUMERIC=C exec perf stat -x, -o "$d/$prog.${SLURMD_NODENAME:-$HOSTNAME}.${SLURM_STEP_ID:-x}.${SLURM_PROCID:-0}.csv" \
    -e cycles:u,instructions:u,ls_any_fills_from_sys.dram_io_all:u,fp_ret_sse_avx_ops.all:u,l2_cache_req_stat.ic_dc_miss_in_l2:u,task-clock \
    -- "$@"
