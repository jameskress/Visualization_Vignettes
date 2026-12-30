#!/usr/bin/env python3
"""Step time and time breakdown of the runs whose summaries are here.

Run in the directory with the summary_*.csv files that reduce_timers.py wrote
(sites/shaheen/README.md, "Generate the stats"):

    plot_performance.py [--numbers numbers.json]

Times are sums over the steps of the mean over the simulation's ranks. Creating
and opening the writer happens before the step loop and is not in total_step,
so a bar is the loop plus that set-up. Where a log has no
time for creating the writer, the bar is marked and the run is named.
"""
import argparse
import json
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import ScalarFormatter

# ---------------------------------------------------------
# HPC PERFORMANCE TUNING (Add these to your SLURM script)
# ---------------------------------------------------------
# export FI_CXI_RX_MATCH_MODE=hybrid      # Prevents hardware queue exhaustion
# export FI_CXI_RDZV_THRESHOLD=16384      # Optimizes small vs large message handling
# export MPICH_OFI_CXI_COUNTER_REPORT=2   # Provides detailed timeout diagnostics
# ---------------------------------------------------------

# The heartbeat starts this many steps after the restart, past the first output.
SKIP_STEPS = 21

runs = {
    "Baseline": "summary_baseline.csv",
    "ADIOS (Data)": "summary_adios_data.csv",
    "Ascent (Data)": "summary_ascent_data.csv",
    "Ascent (Render)": "summary_ascent_render.csv",
    "Ascent (In Transit)": "summary_ascent_intransit_render.csv",
    "Catalyst (Data)": "summary_catalyst_data.csv",
    "Catalyst (Render)": "summary_catalyst_render.csv",
    "Catalyst (In Transit)": "summary_catalyst_intransit_render.csv",
    "Kombyne (Data)": "summary_kombyne_data.csv",
    "Kombyne (Render)": "summary_kombyne_render.csv",
}

# Define a clean color palette for the 10 runs
# Ascent family uses greens, Catalyst family uses blues
colors = {
    "Baseline": "#808080",  # Grey
    "ADIOS (Data)": "#d62728",  # Red
    "Ascent (Data)": "#a1d99b",  # Light Green
    "Ascent (Render)": "#41ab5d",  # Medium Green
    "Ascent (In Transit)": "#006d2c",  # Dark Green
    "Catalyst (Data)": "#9ecae1",  # Light Blue
    "Catalyst (Render)": "#4292c6",  # Medium Blue
    "Catalyst (In Transit)": "#084594",  # Dark Blue
    "Kombyne (Data)": "#fccde5",  # Light Purple/Pink
    "Kombyne (Render)": "#bc80bd",  # Medium Purple
}

# The parts of a bar, from the bottom up.
PARTS = [
    ("compute", "Simulation Compute", "#D3D3D3"),
    ("baseline_other", "Other, as in the Baseline (MPI)", "#A9A9A9"),
    ("extra_other", "Other, beyond the Baseline", "#87CEEB"),
    ("unsplit_other", "Other (no Baseline of this size)", "#FFFFFF"),
    ("init_writer", "Init Writer (before the steps)", "#FFDAB9"),
    ("writer_open", "Writer Open (before the steps)", "#FFA07A"),
    ("write", "Write / Render", "#4682B4"),
]

HEARTBEAT = [  # by row: Ascent, Catalyst, then Kombyne and ADIOS
    "Ascent (Data)",
    "Ascent (Render)",
    "Ascent (In Transit)",
    "Catalyst (Data)",
    "Catalyst (Render)",
    "Catalyst (In Transit)",
    "Kombyne (Data)",
    "Kombyne (Render)",
    "ADIOS (Data)",
]


def load():
    dataframes = {}
    for name, file_path in runs.items():
        try:
            dataframes[name] = pd.read_csv(file_path, index_col="step")
        except FileNotFoundError:
            print(f"Warning: '{file_path}' not found. Skipping {name} in plots.")
    if not dataframes:
        sys.exit("No summary files loaded. Please run reduce_timers.py first.")
    if len({len(df) for df in dataframes.values()}) > 1:
        print(
            "WARNING: the runs differ in their number of steps, so their total "
            "times do not compare: "
            + ", ".join(f"{name}: {len(df)}" for name, df in dataframes.items()),
            file=sys.stderr,
        )
    return dataframes


def print_statistics(dataframes):
    print("\n=== STATISTICS (ACCUMULATED OVER THE STEPS) ===")
    for name, df in dataframes.items():
        print(f"\n[{name}]")
        rss = [df["rss_MB_" + s].max() for s in ("mean", "min", "max")]
        print(
            "  Peak Memory (MB) : Mean: {:.2f} | Min: {:.2f} | Max: {:.2f}".format(*rss)
        )
        for label, column in (
            ("Total Compute (s)", "compute_step"),
            ("Write/Render (s) ", "write_step"),
            ("Total Step (s)   ", "total_step"),
        ):
            t = [df[f"{column}_{s}"].sum() for s in ("mean", "min", "max")]
            print(
                f"  {label}: Mean: {t[0]:.2f} | Lower Bound: {t[1]:.2f} "
                f"| Upper Bound: {t[2]:.2f}"
            )


def creation_not_recorded(dataframes):
    """Runs whose log holds only zeros for creating the writer."""
    return [name for name, df in dataframes.items() if not df["init_writer_mean"].any()]


def breakdown(dataframes):
    """{run: seconds in each of PARTS}; a run's parts add up to its set-up and
    its step loop."""
    bars, other = {}, {}
    for name, df in dataframes.items():
        t = {
            c: float(df[c + "_mean"].sum())
            for c in "total_step compute_step write_step init_writer writer_open".split()
        }
        other[name] = max(0.0, t["total_step"] - t["compute_step"] - t["write_step"])
        bars[name] = dict.fromkeys((key for key, _, _ in PARTS), 0.0)
        bars[name].update(
            compute=t["compute_step"],
            write=t["write_step"],
            init_writer=t["init_writer"],
            writer_open=t["writer_open"],
        )
    for name, bar in bars.items():
        # Kombyne ran on fewer ranks than the baseline (the figure's note).
        if "Baseline" in other and "Kombyne" not in name:
            bar["baseline_other"] = min(other[name], other["Baseline"])
            bar["extra_other"] = other[name] - bar["baseline_other"]
        else:
            bar["unsplit_other"] = other[name]
    return bars


def axis_top(means, quartiles):
    """Room above whichever is higher, the mean or the 75th percentile."""
    return max(max(means), max(quartiles)) * 1.20


def plot_heartbeat(dataframes):
    names = [name for name in HEARTBEAT if name in dataframes]
    if not names:
        print("Warning: only the baseline is here, so no heartbeat plot.")
        return
    ncols = 3
    nrows = (len(names) + ncols - 1) // ncols
    fig, axes = plt.subplots(
        nrows=nrows, ncols=ncols, figsize=(18, 3.5 * nrows), sharex=True
    )
    axes = np.atleast_1d(axes).flatten()
    for i, name in enumerate(names):
        df, ax = dataframes[name], axes[i]
        since = df.index - df.index.min()
        if (since >= SKIP_STEPS).any():
            df, since = df[since >= SKIP_STEPS], since[since >= SKIP_STEPS]
        ax.fill_between(
            since,
            df["total_step_p25"],
            df["total_step_p75"],
            alpha=0.3,
            color=colors[name],
            label="25%-75% Quartiles",
        )
        ax.plot(
            since,
            df["total_step_mean"],
            color=colors[name],
            linewidth=1.5,
            label="Mean Time",
        )
        ax.set_ylabel("Time per Step (s)", fontsize=10)
        ax.set_title(name, fontsize=12, fontweight="bold", loc="left", pad=3)
        ax.grid(True, which="both", ls="--", alpha=0.5)
        ax.set_ylim(0, axis_top(df["total_step_mean"], df["total_step_p75"]))
        formatter = ScalarFormatter()
        formatter.set_scientific(False)
        ax.yaxis.set_major_formatter(formatter)
        ax.legend(loc="upper right", fontsize=8)
        if i >= len(names) - ncols:
            ax.set_xlabel("Steps Since Restart", fontsize=12)
            ax.tick_params(labelbottom=True)
    for ax in axes[len(names) :]:
        fig.delaxes(ax)
    fig.suptitle(
        f"Time per Step (after the first {SKIP_STEPS} steps)",
        fontsize=16,
        fontweight="bold",
        y=1.02,
    )
    fig.tight_layout()
    fig.savefig("fig_heartbeat_plot.png", dpi=300, bbox_inches="tight")


def plot_breakdown(bars, unrecorded=()):
    fig, ax = plt.subplots(figsize=(12, 8))
    x = np.arange(len(bars))
    bottom = np.zeros(len(bars))
    for key, label, colour in PARTS:
        height = np.array([bar[key] for bar in bars.values()])
        if height.any():
            ax.bar(
                x,
                height,
                0.8,
                bottom=bottom,
                color=colour,
                edgecolor="black",
                label=label,
                zorder=3,
            )
            bottom += height
    for i, name in enumerate(bars):
        ax.text(
            x[i],
            bottom[i] + max(bottom) * 0.015,
            f"{bottom[i]:.1f}s"
            + ("*" if "Kombyne" in name else "")
            + ("\u2020" if name in unrecorded else ""),
            ha="center",
            va="bottom",
            fontweight="bold",
            fontsize=11,
            zorder=4,
        )
    ax.set_ylabel("Accumulated Time, Mean over Ranks (seconds)", fontsize=12)
    ax.set_title(
        "Time Breakdown: Writer Set-up and All Steps", fontsize=14, fontweight="bold"
    )
    ax.set_xticks(x, list(bars), fontsize=10, rotation=25, ha="right")
    ax.set_ylim(0, max(bottom) * 1.12)
    # Beside the bars, so that it cannot hide one.
    ax.legend(
        loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=10, edgecolor="black"
    )
    ax.grid(axis="y", linestyle="--", alpha=0.7, zorder=0)
    if any("Kombyne" in name for name in bars):
        fig.text(
            0.1,
            0.02,
            "* Note: Kombyne runs executed on 1024 procs (32 nodes) vs. 4096 procs "
            "(64 nodes) for other runs.",
            ha="left",
            fontsize=9,
            style="italic",
        )
    if unrecorded:
        fig.text(
            0.1,
            0.0,
            "\u2020 The time to create the writer was not recorded, so it is missing "
            "from this bar.",
            ha="left",
            fontsize=9,
            style="italic",
        )
    fig.tight_layout(rect=[0, 0.05, 1, 1])
    fig.savefig("fig_overhead_stacked_bar.png", dpi=300, bbox_inches="tight")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--numbers", help="also write the bars' numbers to this JSON file")
    args = ap.parse_args()
    dataframes = load()
    print_statistics(dataframes)
    bars = breakdown(dataframes)
    plot_heartbeat(dataframes)
    unrecorded = creation_not_recorded(dataframes)
    if unrecorded:
        print(
            "WARNING: the time to create the writer was not recorded: "
            + ", ".join(unrecorded),
            file=sys.stderr,
        )
    plot_breakdown(bars, unrecorded)
    if args.numbers:
        with open(args.numbers, "w") as f:
            json.dump(bars, f, indent=1)
    print("Figures written.")


if __name__ == "__main__":
    main()
