#!/bin/bash
# Per-node telemetry sampler for Paper 2 runs (one task per node, 1 Hz).
# Usage: node_sampler.sh <out_dir> [interval_s]
# Writes <out_dir>/<hostname>.csv until killed. Reads only world-readable
# files: Cray pm_counters (power, energy), /proc (CPU, memory, load) and the
# Slingshot NIC's telemetry counters. A missing source gives empty columns.
out=${1:?usage: node_sampler.sh <out_dir> [interval_s]}
dt=${2:-1}
mkdir -p "$out" || exit 1
host=$(hostname -s)
f="$out/$host.csv"
pm=/sys/cray/pm_counters
nic=/sys/class/cxi/cxi0/device/telemetry
pm_keys="power energy cpu_power cpu_energy memory_power memory_energy cpu0_temp cpu1_temp"
nic_keys="hni_sts_tx_ok_octets hni_sts_rx_ok_octets pct_no_tct_nacks pct_no_mst_nacks pct_no_trs_nacks pct_bad_seq_nacks pct_retry_srb_requests pct_req_blocked_retry pct_retry_mst_get pct_retry_trs_put"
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
# on a pipe nobody writes to is the sleep.
exec 9<> <(:)
while :; do
  line=$(date +%s.%N)
  for k in $pm_keys; do
    v=""; [ -r "$pm/$k" ] && read -r v _ < "$pm/$k"; line+=",$v"
  done
  read -r _ u n s i w q sq _ < /proc/stat
  line+=",$u,$n,$s,$i,$w,$q,$sq"
  t=""; a=""
  while read -r key val _; do
    case $key in MemTotal:) t=$val ;; MemAvailable:) a=$val; break ;; esac
  done < /proc/meminfo
  read -r l1 _ < /proc/loadavg
  line+=",$t,$a,$l1"
  for k in $nic_keys; do
    v=""; [ -r "$nic/$k" ] && read -r v < "$nic/$k"; line+=",${v%%@*}"
  done
  echo "$line" >> "$f"
  read -r -t "$dt" -u 9 _
done
