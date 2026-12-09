#!/usr/bin/env python3
"""Summarise the --counters repeat's perf stat files (#254).

Usage: summarize_counters.py <telemetry_dir>/counters <out.json> [--expect <program>=<ranks> ...]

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

Per program, files_unreadable counts rank files perf wrote nothing
countable into; tars_bad counts node tars that cannot be read at all. With
--expect, ranks_missing is how many of the ranks the job launched have no
file (a node whose collection failed, or no counters directory at all),
and a summary is written even when no file could be read. Each
derived figure uses only the ranks that report both of its events
(ipc_ranks, ghz_ranks); a sum over the ranks that report an event comes
with <event>_ranks.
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


def summarize(counters_dir, expect=None):
    """Per program sums and derived figures. `expect`: {program: ranks} the
    job launched; a program with fewer readable rank files says how many
    are missing (a node whose tar failed leaves no file at all)."""
    progs = {}  # program -> [ {event: (value, fraction)} per rank ]
    unreadable = {}  # program -> rank files present with nothing countable
    bad = 0  # tars that cannot be read (their files cannot be named)
    # No directory at all (every node's collection failed) is every rank
    # missing, not no summary.
    names = sorted(os.listdir(counters_dir)) if os.path.isdir(counters_dir) else []
    for name in names:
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
                    if not data:
                        unreadable[prog] = unreadable.get(prog, 0) + 1
                        continue
                    progs.setdefault(prog, []).append(data)
        except (OSError, tarfile.TarError):
            bad += 1
    out = {"tars_bad": bad, "programs": {}}
    for prog in sorted(set(progs) | set(unreadable) | set(expect or {})):
        ranks = progs.get(prog, [])
        rec = {"ranks": len(ranks), "files_unreadable": unreadable.get(prog, 0)}
        if expect and prog in expect:
            rec["ranks_expected"] = expect[prog]
            # A rank with an unreadable file is not missing: its file is there.
            rec["ranks_missing"] = max(
                expect[prog] - len(ranks) - rec["files_unreadable"], 0
            )
        fracs = [f for r in ranks for (_, f) in r.values()]
        rec["counted_fraction_min"] = round(min(fracs), 4) if fracs else None
        for event in sorted(set(EVENTS.values())):
            have = [r[event][0] for r in ranks if event in r]
            rec[event] = sum(have) if have else None
            rec[event + "_ranks"] = len(have)

        def both(a, b):
            """Sums of a and b over the ranks that report both."""
            pairs = [(r[a][0], r[b][0]) for r in ranks if a in r and b in r]
            return sum(x for x, _ in pairs), sum(y for _, y in pairs), len(pairs)

        # Each derived figure from the same ranks for both of its events.
        ins, cyc, n_ipc = both("instructions", "cycles")
        rec["ipc"] = round(ins / cyc, 3) if n_ipc and cyc else None
        rec["ipc_ranks"] = n_ipc
        cyc2, clk_ms, n_ghz = both("cycles", "task_clock_ms")
        rec["ghz"] = round(cyc2 / (clk_ms / 1e3) / 1e9, 3) if n_ghz and clk_ms else None
        rec["ghz_ranks"] = n_ghz
        rec["cpu_s"] = (
            round(rec["task_clock_ms"] / 1e3, 3)
            if rec["task_clock_ms"] is not None
            else None
        )
        rec["dram_fill_bytes"] = (
            rec["dram_fills"] * 64 if rec["dram_fills"] is not None else None
        )
        out["programs"][prog] = rec
    return out


def main(argv):
    args = argv[1:]
    expect = {}
    while "--expect" in args:
        i = args.index("--expect")
        prog, _, n = args[i + 1].partition("=")
        expect[prog] = int(n)
        del args[i : i + 2]
    if len(args) != 2:
        print(__doc__.strip().splitlines()[2])
        return 2
    out = summarize(args[0], expect)
    if not out["programs"]:
        print("counters: no perf files and no --expect; no summary written")
        return 1
    with open(args[1], "w") as handle:
        json.dump(out, handle, indent=1)
    for prog, rec in out["programs"].items():
        print(
            "counters: %s %d ranks%s, IPC %s, %s GHz"
            % (
                prog,
                rec["ranks"],
                " (%d missing)" % rec["ranks_missing"]
                if rec.get("ranks_missing")
                else "",
                rec["ipc"],
                rec["ghz"],
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
