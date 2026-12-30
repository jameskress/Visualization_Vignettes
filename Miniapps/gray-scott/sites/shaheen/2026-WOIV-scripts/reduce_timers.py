import pandas as pd
import numpy as np
import multiprocessing
import os
from pathlib import Path
import argparse
import json
import sys

# Two input formats, one output (#71):
#  * runs made before #26 (the 2026 WOIV runs): writer_timers/rank_<r>.csv,
#    one row per step, timers in seconds;
#  * newer runs: a run directory under perf/ (or its steps/ folder) with
#    steps/node_<r>.jsonl (one file per node; steps/rank_<r>.jsonl, one per
#    rank, before schema 4), one JSON object per step per rank: timers in "t" (seconds),
#    rss_MB at top level. The new log calls init_writer create_writer.
# Either way the summary CSV has the same columns, so plot_performance.py
# reads both. A JSONL log also gets a column for every other timer and
# counter its records hold (the reader's ADIOS_Wait and ADIOS_EndStep, the
# writer's io and halo, counters as c_<name>, sys_s and user_s), so nothing
# the run measured is dropped; a timer a rank never logged is left out of
# that rank's statistics rather than counted as zero.
COLS = [
    "step",
    "rss_MB",
    "init_writer",
    "writer_open",
    "compute_step",
    "write_step",
    "total_step",
]
# Always present, as before: 0.0 where a log does not have them.
LEGACY = [
    "total_step",
    "compute_step",
    "write_step",
    "init_writer",
    "writer_open",
    "rss_MB",
]


# Define the percentiles for the heartbeat plot
def p25(x):
    return np.nanpercentile(x, 25) if np.isfinite(x).any() else np.nan


def p75(x):
    return np.nanpercentile(x, 75) if np.isfinite(x).any() else np.nan


def load_csv(file_path):
    """Loads only the necessary columns from a single rank's CSV to save memory.

    As for the JSONL logs, a file that cannot be read, or that lacks a value,
    stops the reduction rather than leave that rank out.
    """
    try:
        df = pd.read_csv(file_path, usecols=COLS)
    except (OSError, ValueError) as e:  # pandas' parser errors are ValueErrors
        raise RuntimeError(f"{file_path}: cannot read it ({e})") from e
    if df.empty or df.isna().any(axis=None):
        raise RuntimeError(f"{file_path}: no step records, or one is cut")
    return df


def load_jsonl(file_path):
    """One file's step records (one rank's, or every rank's on a node).

    A bad line or a record without rss_MB or total_step stops the reduction:
    dropping a rank would report a summary of the other ranks as complete.
    """
    rows = []
    with open(file_path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
                t = r["t"]
                row = {
                    "step": int(r["step"]),
                    "rss_MB": float(r["rss_MB"]),
                    "init_writer": t.get("create_writer", t.get("init_writer", 0.0)),
                    "writer_open": t.get("writer_open", 0.0),
                    "compute_step": t.get("compute_step", 0.0),
                    "write_step": t.get("write_step", 0.0),
                    "total_step": float(t["total_step"]),
                }
                for name, value in t.items():
                    if name not in row and name != "create_writer":
                        # null is a value that was not measured (NaN in the
                        # log, e.g. Step_Latency without the writer's stamp)
                        row[name] = float("nan") if value is None else float(value)
                for name, value in (r.get("c") or {}).items():
                    row["c_" + name] = float(value)
                for name in ("sys_s", "user_s"):
                    if name in r:
                        row[name] = float(r[name])
                rows.append(row)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                raise RuntimeError(f"{file_path}:{n}: bad step record ({e!r})") from e
    if not rows:
        raise RuntimeError(f"{file_path}: no step records")
    return pd.DataFrame(rows)


def rank_count(run_dir):
    """The number of ranks in the run's own record (metadata.json), which every
    run with JSONL logs has: one that is missing or cannot be read is an error."""
    run = Path(run_dir).resolve()
    run = run.parent if run.name == "steps" else run
    path = run / "metadata.json"
    try:
        with open(path, encoding="utf-8") as f:
            ranks = int(json.load(f)["mpi"]["ranks"])
        if ranks < 1:
            raise ValueError(f"{ranks} ranks")
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as e:
        raise RuntimeError(f"{path}: cannot read the rank count ({e!r})") from e
    return ranks


def reduce_run_data(run_dir, output_csv, complete=False):
    print(f"Processing directory: {run_dir}...")

    # New-format step files first; fall back to the old per-rank CSVs.
    files = sorted(Path(run_dir).rglob("node_*.jsonl")) + sorted(
        Path(run_dir).rglob("rank_*.jsonl")
    )
    loader = load_jsonl
    if not files:
        files = list(Path(run_dir).rglob("*.csv"))
        loader = load_csv
    if not files:
        print(f"No node_*.jsonl, rank_*.jsonl or CSV files found in {run_dir}")
        sys.exit(1)

    print(
        f"Found {len(files)} timer files ({'JSONL' if loader is load_jsonl else 'CSV'}). Reducing in parallel..."
    )

    # 1. Read all files in parallel (Max out the node's CPU/Disk IO)
    # multiprocessing.Pool, in chunks, not ProcessPoolExecutor: submitting
    # 122880 files one by one to Python 3.10's ProcessPoolExecutor can
    # deadlock (its wake-up pipe fills while its feeder thread waits), which
    # stalled a 1920-node reduction for 4 hours twice. Reading is I/O
    # bound, so a few dozen workers are enough.
    workers = max(1, min(64, os.cpu_count() or 1, len(files)))
    chunk = max(1, len(files) // (workers * 8))
    with multiprocessing.Pool(workers) as pool:
        dfs = list(pool.imap(loader, files, chunksize=chunk))

    # 2. Concatenate into one master dataframe
    full_df = pd.concat(dfs, ignore_index=True)

    # A step that some ranks did not log is a statistic over the others only.
    ranks = full_df.groupby("step").size()
    try:
        # The old CSV logs are from before metadata.json.
        recorded = rank_count(run_dir) if loader is load_jsonl else 0
    except RuntimeError as e:
        if complete:
            raise
        print(f"WARNING: {e}; a missing rank would not be seen", file=sys.stderr)
        recorded = 0
    expected = max(ranks.max(), recorded)
    short = ranks[ranks < expected]
    if not short.empty:
        message = (
            f"{run_dir}: not every rank logged every step: step {short.index[0]} "
            f"has {short.iloc[0]} of {expected} ranks ({len(short)} such steps)"
        )
        if complete:
            raise RuntimeError(message)
        print("WARNING: " + message, file=sys.stderr)

    # Define the exhaustive statistical metrics we want for every column
    metrics = ["mean", "min", "max", p25, p75]

    # 3. Group by step and calculate aggregations across all 3000+ ranks:
    # the legacy columns first (in their old order), then every other one
    # by name. NaN (a timer this rank did not log) is skipped, not zero.
    extra = sorted(c for c in full_df.columns if c != "step" and c not in LEGACY)
    summary = full_df.groupby("step").agg({c: metrics for c in LEGACY + extra})

    # Flatten the multi-level column names (e.g., 'total_step', 'mean' -> 'total_step_mean')
    summary.columns = ["_".join(col).strip() for col in summary.columns.values]

    # Save to a tiny summary file
    summary.to_csv(output_csv)
    print(f"Success! Saved exhaustive summary to: {output_csv}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Reduce thousands of Gray-Scott rank CSVs into one summary file."
    )
    parser.add_argument(
        "input_dir",
        help="A run's perf/<run> directory (new log) or its writer_timers/ directory (runs before #26)",
    )
    parser.add_argument(
        "output_file",
        help="Name of the output summary CSV (e.g., summary_catalyst.csv)",
    )
    parser.add_argument(
        "--complete",
        action="store_true",
        help="fail, rather than warn, when a rank did not log every step or the run's rank count cannot be read",
    )
    args = parser.parse_args()

    reduce_run_data(args.input_dir, args.output_file, args.complete)
