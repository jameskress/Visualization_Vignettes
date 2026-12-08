#!/usr/bin/env python3
"""Summarise the --counters repeat's perf stat files (#254).

Usage: summarize_counters.py <telemetry_dir>/counters <out.json>

Reads every <node>.tar the job wrote (perf_rank_wrap.sh: one perf stat CSV
per rank, named <program>.<node>.<step>.<rank>.csv) and writes, per program:

* ranks: how many ranks reported;
* the sums over ranks of each event (cycles, instructions, DRAM fills, FP
  operations, L2 misses) and of task-clock (CPU seconds);
* ipc = instructions / cycles;
* ghz = cycles / task-clock seconds / 1e9, the effective user-mode clock;
* dram_fill_bytes = DRAM fills x 64 (a traffic proxy, not bandwidth);
* counted_fraction_min: the lowest share of the run an event was counted
  in, over ranks and events (1.0: no multiplexing).

A rank whose file is missing or unreadable is counted in files_bad.
Standard library only.
"""
import csv
import io
import json
import os
import sys
import tarfile

EVENTS = {
    "cycles:u": "cycles",
    "instructions:u": "instructions",
    "ls_any_fills_from_sys.dram_io_all:u": "dram_fills",
    "fp_ret_sse_avx_ops.all:u": "fp_ops",
    "l2_cache_req_stat.ic_dc_miss_in_l2:u": "l2_misses",
    "task-clock": "task_clock_ms",
    "task-clock:u": "task_clock_ms",  # how perf 5.x/6.x on Shaheen prints it
}


def parse(text):
    """{name: (value, counted fraction)} from one perf stat -x, file."""
    out = {}
    for row in csv.reader(io.StringIO(text)):
        if not row or row[0].startswith("#") or len(row) < 3:
            continue
        name = EVENTS.get(row[2])
        if not name:
            continue
        try:
            value = float(row[0])
        except ValueError:
            continue  # "<not counted>" or "<not supported>"
        try:
            frac = float(row[4]) / 100.0 if len(row) > 4 and row[4] else 1.0
        except ValueError:
            frac = 1.0
        out[name] = (value, frac)
    return out


def summarize(counters_dir):
    progs = {}
    bad = 0
    for name in sorted(os.listdir(counters_dir)):
        if not name.endswith(".tar"):
            continue
        try:
            with tarfile.open(os.path.join(counters_dir, name)) as tar:
                for member in tar.getmembers():
                    if not (member.isfile() and member.name.endswith(".csv")):
                        continue
                    prog = os.path.basename(member.name).split(".", 1)[0]
                    data = parse(
                        tar.extractfile(member).read().decode("utf-8", "replace")
                    )
                    if "cycles" not in data:
                        bad += 1
                        continue
                    p = progs.setdefault(prog, {"ranks": 0, "sums": {}, "frac": 1.0})
                    p["ranks"] += 1
                    for key, (value, frac) in data.items():
                        p["sums"][key] = p["sums"].get(key, 0.0) + value
                        p["frac"] = min(p["frac"], frac)
        except (OSError, tarfile.TarError):
            bad += 1
    out = {"files_bad": bad, "programs": {}}
    for prog, p in sorted(progs.items()):
        s = p["sums"]
        cpu_s = s.get("task_clock_ms", 0.0) / 1e3
        rec = {"ranks": p["ranks"], "counted_fraction_min": round(p["frac"], 4)}
        rec.update({k: v for k, v in sorted(s.items())})
        rec["cpu_s"] = round(cpu_s, 3)
        rec["ipc"] = (
            round(s["instructions"] / s["cycles"], 3) if s.get("cycles") else None
        )
        rec["ghz"] = (
            round(s["cycles"] / cpu_s / 1e9, 3) if cpu_s and s.get("cycles") else None
        )
        rec["dram_fill_bytes"] = s["dram_fills"] * 64 if "dram_fills" in s else None
        out["programs"][prog] = rec
    return out


def main(argv):
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[2])
        return 2
    out = summarize(argv[1])
    if not out["programs"]:
        print("counters: no readable perf files; no summary written")
        return 1
    with open(argv[2], "w") as handle:
        json.dump(out, handle, indent=1)
    for prog, rec in out["programs"].items():
        print(
            "counters: %s %d ranks, IPC %s, %s GHz"
            % (prog, rec["ranks"], rec["ipc"], rec["ghz"])
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
