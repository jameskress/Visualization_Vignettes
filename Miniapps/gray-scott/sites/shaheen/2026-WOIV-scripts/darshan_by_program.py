#!/usr/bin/env python3
"""Split a Darshan log's I/O between the simulation and the reader (#254).

Usage: darshan-parser <log> | darshan_by_program.py --sim-ranks N > out.json

An in transit run launched as one MPMD srun (`srun sim : reader`) is one MPI
job, so Darshan writes one log for both programs, named after the first
(gray-scott), with nprocs = simulation + reader ranks (measured on Shaheen,
8 Dec 2026: nprocs 4128 = 4096 + 32). Its --total line mixes the two. This
reads darshan-parser's per-record output and sums, per program, the POSIX,
MPI-IO and STDIO byte, operation and time counters: ranks below N are the
simulation (it is first on the srun line), the rest the reader. Records
Darshan reduced across ranks (rank -1, a file every rank opened) cannot be
split and are summed under "shared".

A log with nprocs <= N (a job that launched each program with its own srun,
one log per program) is reported whole under its executable's name.
Standard library only.
"""
import argparse
import json
import os
import sys

MODULES = ("POSIX", "MPIIO", "STDIO")
# darshan-parser prints the MPI-IO module as "MPI-IO" but names its counters
# MPIIO_* (darshan 3.4.7).
MODULE_ALIASES = {"MPI-IO": "MPIIO"}
SUFFIXES = (
    "BYTES_READ",
    "BYTES_WRITTEN",
    "READS",
    "WRITES",
    "OPENS",
    "F_READ_TIME",
    "F_WRITE_TIME",
    "F_META_TIME",
    # MPI-IO has no plain READS/WRITES/OPENS: one counter per category
    "INDEP_READS",
    "INDEP_WRITES",
    "COLL_READS",
    "COLL_WRITES",
    "SPLIT_READS",
    "SPLIT_WRITES",
    "NB_READS",
    "NB_WRITES",
    "INDEP_OPENS",
    "COLL_OPENS",
)


def split(lines, sim_ranks):
    nprocs, exe = None, None
    out = {}
    for line in lines:
        if line.startswith("#"):
            if line.startswith("# nprocs:"):
                nprocs = int(line.split(":", 1)[1])
            elif line.startswith("# exe:"):
                exe = (
                    line.split(":", 1)[1].strip().split()[0]
                    if line.split(":", 1)[1].strip()
                    else None
                )
            continue
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 5:
            continue
        module, rank, _record, counter, value = parts[:5]
        module = MODULE_ALIASES.get(module, module)
        if module not in MODULES or not counter.startswith(module + "_"):
            continue
        suffix = counter[len(module) + 1 :]
        if suffix not in SUFFIXES:
            continue
        try:
            rank, value = int(rank), float(value)
        except ValueError:
            continue
        if value < 0:  # Darshan's -1: not recorded
            continue
        if nprocs is not None and nprocs <= sim_ranks:
            who = os.path.basename(exe) if exe else "all"
        elif rank < 0:
            who = "shared"
        else:
            who = "simulation" if rank < sim_ranks else "reader"
        d = out.setdefault(who, {})
        key = module.lower() + "_" + suffix.lower()
        d[key] = d.get(key, 0.0) + value
    return {"nprocs": nprocs, "sim_ranks": sim_ranks, "exe": exe, "programs": out}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sim-ranks", type=int, required=True)
    args = ap.parse_args(argv)
    json.dump(split(sys.stdin, args.sim_ranks), sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
