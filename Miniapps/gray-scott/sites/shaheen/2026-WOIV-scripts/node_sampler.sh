#!/bin/bash
# Per-node telemetry sampler for Paper 2 runs (one task per node, 1 Hz).
# Usage: node_sampler.sh <out_dir> [interval_s]
# Writes <out_dir>/<hostname>.csv until killed. Reads only world-readable
# files: Cray pm_counters (power, energy), /proc (CPU, memory, load) and the
# Slingshot NIC's telemetry counters. A missing source gives empty columns.
#
# Also, per Slurm step of this job (#254), from the job's cgroup v2 tree,
# which Slurm leaves readable to the job's user:
#   <out_dir>/cgroup/<hostname>.steps.csv     every tick: each step's memory
#       (memory.current and memory.stat anon, file, shmem, bytes), CPU time
#       (cpu.stat usage_usec) and number of tasks on this node
#   <out_dir>/cgroup/<hostname>.taskpeak.csv  every 5th tick: each task's
#       memory.peak (bytes), the high-water mark of that rank (task_special,
#       Slurm's cgroup for the step's non-task processes, is skipped)
# They sit in a subdirectory so readers of <out_dir>/*.csv see only the
# per-node files. Without a readable cgroup tree they hold the header only.
out=${1:?usage: node_sampler.sh <out_dir> [interval_s]}
dt=${2:-1}
mkdir -p "$out" || exit 1
host=$(hostname -s)
f="$out/$host.csv"
# The GS_SAMPLER_* overrides are for the tests only.
pm=${GS_SAMPLER_PM:-/sys/cray/pm_counters}
nic=${GS_SAMPLER_NIC:-/sys/class/cxi/cxi0/device/telemetry}
pm_keys="power energy cpu_power cpu_energy memory_power memory_energy cpu0_temp cpu1_temp"
# Pause (flow control) and link-level retry counters show congestion and a
# bad link (#254); added at the end so earlier columns keep their places.
nic_keys="hni_sts_tx_ok_octets hni_sts_rx_ok_octets pct_no_tct_nacks pct_no_mst_nacks pct_no_trs_nacks pct_bad_seq_nacks pct_retry_srb_requests pct_req_blocked_retry pct_retry_mst_get pct_retry_trs_put hni_pause_sent hni_pause_recv_0 hni_pause_xoff_sent_0 hni_llr_rx_replay_event hni_llr_tx_discard hni_llr_rx_bad_lossless"
# The job's cgroup: /proc/self/cgroup is "0::/system.slice/.../<job>/step_N/..."
# for this step; its job directory holds every step of the job.
# cgroup v2 is the "0::" line (a hybrid node lists v1 controllers too).
cg=""
while read -r line; do
  case $line in 0::*) cg=${line#0::} ;; esac
done < /proc/self/cgroup
jobcg=""
case $cg in */step_*) jobcg=/sys/fs/cgroup${cg%%/step_*} ;; esac
jobcg=${GS_SAMPLER_JOBCG:-$jobcg}
[ -n "$jobcg" ] || echo "node_sampler: no cgroup v2 step path in /proc/self/cgroup; no per-step files" >&2
mkdir -p "$out/cgroup"
fs="$out/cgroup/$host.steps.csv"
ft="$out/cgroup/$host.taskpeak.csv"
echo "time_s,step,mem_current,anon,file,shmem,cpu_usage_usec,ntasks" > "$fs"
echo "time_s,step,task,memory_peak" > "$ft"
tick=0
{
  printf "time_s"
  for k in $pm_keys; do printf ",pm_%s" "$k"; done
  printf ",cpu_user,cpu_nice,cpu_system,cpu_idle,cpu_iowait,cpu_irq,cpu_softirq,mem_total_kb,mem_available_kb,load1"
  for k in $nic_keys; do printf ",nic_%s" "$k"; done
  printf "\n"
} > "$f"
trap 'exit 0' TERM INT
# No forks in the loop but date. Slurm starts this --overlap step on CPUs 0
# and 192, the core local rank 0 of the simulation runs on, and the 20 forks
# a second of the earlier loop (cut, cat, awk, sleep) made the 1024-node
# simulation step 37 ms instead of 27 (sites/shaheen/README.md, "Core 0 and
# the single slow rank at 1024 nodes"). Builtins read every source; read -t
# on a pipe is the sleep.
exec 9<> <(:)
# Bash loses the timer of read -t when it fires just before the read starts,
# and the read then never ends (AGENTS.md). A line from this helper ends it:
# each lost timer costs a node at most this many seconds of samples, not the
# rest of the run. It is one sleep a minute, outside the loop, and only adds a sample.
# The helper goes with the sampler; if that was killed outright, after its
# current sleep.
{
  trap 'kill $! 2>/dev/null; exit 0' TERM
  while kill -0 $$ 2>/dev/null; do
    sleep "${GS_SAMPLER_WAKE:-60}" &
    wait $!
    echo
  done
} >&9 &
waker=$!
trap 'kill $waker 2>/dev/null' EXIT
while :; do
  line=$(date +%s.%N)
  for k in $pm_keys; do
    v=""; [ -r "$pm/$k" ] && read -r v _ < "$pm/$k"; line+=",$v"
  done
  u=""; n=""; s=""; i=""; w=""; q=""; sq=""
  read -r _ u n s i w q sq _ < /proc/stat
  line+=",$u,$n,$s,$i,$w,$q,$sq"
  t=""; a=""
  while read -r key val _; do
    case $key in MemTotal:) t=$val ;; MemAvailable:) a=$val; break ;; esac
  done < /proc/meminfo
  l1=""; read -r l1 _ < /proc/loadavg
  line+=",$t,$a,$l1"
  for k in $nic_keys; do
    v=""; [ -r "$nic/$k" ] && read -r v < "$nic/$k"; line+=",${v%%@*}"
  done
  echo "$line" >> "$f"
  t0=${line%%,*}
  for sd in ${jobcg:+"$jobcg"/step_*}; do
    [ ! -r "$sd/memory.current" ] && continue
    st=${sd##*/step_}
    mc=""; read -r mc < "$sd/memory.current"
    an=""; fl=""; sh=""
    while read -r key val; do
      case $key in anon) an=$val ;; file) fl=$val ;; shmem) sh=$val; break ;; esac
    done < "$sd/memory.stat"
    cu=""
    while read -r key val; do
      [ "$key" = usage_usec ] && { cu=$val; break; }
    done < "$sd/cpu.stat"
    # Ranks only: task_[0-9]* skips Slurm's user/task_special cgroup,
    # which holds the step's non-task processes.
    nt=0
    for td in "$sd"/user/task_[0-9]*; do [ -d "$td" ] && ((nt++)); done
    echo "$t0,$st,$mc,$an,$fl,$sh,$cu,$nt" >> "$fs"
    if ((tick % 5 == 0)); then
      for td in "$sd"/user/task_[0-9]*; do
        [ ! -r "$td/memory.peak" ] && continue
        # Only a value this read returned: a task that exits between the
        # check and the read must not get the previous task's peak.
        # (stderr first, so a failing redirection is silenced too; a value
        # without a trailing newline still counts.)
        pk=""
        read -r pk 2>/dev/null < "$td/memory.peak"
        [ -n "$pk" ] && echo "$t0,$st,${td##*/task_},$pk" >> "$ft"
      done
    fi
  done
  ((tick++))
  read -r -t "$dt" -u 9 _
done
