#!/usr/bin/env python3
"""Paper 2 scaling figures from the summary CSVs that reduce.sh writes.

Run in the directory with the summary_*.csv files:

    scalability_plotting.py [--numbers numbers.json]

A summary is named for its run: summary_strong_N0256_ascent_render.csv, or
..._r01.csv and so on for repeats. Every size found is plotted, and a size with
repeats is shown by their median. The breakdown and the time per step show one
repeat, so that the parts add up: the one with the median loop time or, of an
even number, the faster of the middle two. Without its set-up part a bar can
then be less than the median in the scaling figures. Workloads not in STYLE
(volume, isosurface) have no figure; their names are printed.

Times are sums over the steps of the mean over the simulation's ranks. "Loop"
is total_step. Creating and opening the writer happens before the loop and is
not in total_step, so the breakdown shows it as a part of its own.
"""
import argparse
import glob
import json
import re
import statistics
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

STYLE = {  # workload: (label, inline colour, in transit colour)
    "baseline": ("Baseline", "#808080", None),
    "adios_data": ("ADIOS (Data)", "#d62728", "#8b0000"),
    "ascent_data": ("Ascent (Data)", "#98df8a", None),
    "ascent_render": ("Ascent (Render)", "#2ca02c", "#006400"),
    "catalyst_data": ("Catalyst (Data)", "#aec7e8", None),
    "catalyst_render": ("Catalyst (Render)", "#1f77b4", "#00008b"),
}
TRANSIT_WORKLOADS = ["ascent_render", "catalyst_render", "adios_data"]
# In transit runs and the inline run with the same nodes and grid.
TRANSIT = [
    ("small", 64, "weak_N0064"),  # 2048^3
    ("compressed", 512, "weak_N0512"),  # 4096^3
    ("hero3072", 3072, None),  # 8192^3: no inline run of this size
    ("hero", 4096, "weak_N4096"),  # 8192^3
]
SWEEP = [  # staging nodes for 4096 simulation nodes
    (64, "transit_sweep_64_N4096_S064"),
    (128, "transit_sweep_128_N4096_S128"),
    (256, "transit_hero_N4096"),
    (384, "transit_sweep_384_N4096_S384"),
]
ONE_REPEAT = (
    "With repeats: the median run by loop time, or the faster of the middle two"
)
SKIP_STEPS = 21  # the heartbeat leaves out the first output after the restart
PARTS = [
    ("compute", "Compute", "#D3D3D3"),
    ("baseline_other", "Other, as in the baseline", "#A9A9A9"),
    ("extra_other", "Other, beyond the baseline", "#87CEEB"),
    ("unsplit_other", "Other (no baseline run)", "#FFFFFF"),
    ("write", "Write/Render", "#4682B4"),
    ("setup", "Writer set-up, before the loop", "#FFA07A"),
]


def load(run):
    """The summaries of a run and its repeats."""
    names = glob.glob(f"summary_{run}.csv") + glob.glob(f"summary_{run}_r[0-9]*.csv")
    return [pd.read_csv(name) for name in sorted(names)]


def median_repeat(repeats):
    """The repeat with the median loop time; of an even number of repeats, the
    faster of the middle two (ONE_REPEAT)."""
    in_order = sorted(repeats, key=lambda df: df["total_step_mean"].sum())
    return in_order[(len(in_order) - 1) // 2]


def split(df):
    """The seconds in each of COLUMNS, and in the rest of the loop."""
    t = {c: float(df[c + "_mean"].sum()) for c in COLUMNS}
    t["other"] = max(0.0, t["total_step"] - t["compute_step"] - t["write_step"])
    return t


def seconds(run, *columns):
    """Seconds in these timers, the median over the repeats, or None."""
    repeats = load(run)
    if not repeats:
        return None
    return statistics.median(
        float(sum(df[c + "_mean"].sum() for c in columns)) for df in repeats
    )


def sizes(kind):
    """The node counts that have a plotted summary of this kind."""
    found = set()
    for name in glob.glob(f"summary_{kind}_N*.csv"):
        m = re.fullmatch(rf"summary_{kind}_N(\d+)_(\w+?)(_r\d+)?\.csv", name)
        if m and m.group(2) in STYLE:
            found.add(int(m.group(1)))
    return sorted(found)


def not_plotted():
    """The strong and weak scaling workloads here that have no figure."""
    found = set()
    for name in glob.glob("summary_*_N*.csv"):
        m = re.fullmatch(r"summary_(strong|weak)_N\d+_(\w+?)(_r\d+)?\.csv", name)
        if m and m.group(2) not in STYLE:
            found.add(m.group(2))
    return sorted(found)


def scaling(kind):
    """{workload: {"seconds": {nodes: s}, "ratio": {nodes: T_smallest / T}}}.

    The ratio is the speedup or the efficiency, against the smallest size that
    any workload ran at; None for a workload without a run there.
    """
    out = {}
    nodes = sizes(kind)
    for workload in STYLE:
        times = {n: seconds(f"{kind}_N{n:04d}_{workload}", "total_step") for n in nodes}
        times = {n: t for n, t in times.items() if t is not None}
        if not times:
            continue
        first = times.get(nodes[0])
        ratio = {n: first / t for n, t in times.items()} if first else None
        if ratio is None:
            print(f"{kind} {workload}: no run on {nodes[0]} nodes, so no ratio")
        out[workload] = {"seconds": times, "ratio": ratio}
    return out


def breakdown():
    """{(workload, nodes): seconds in each of PARTS} of the strong scaling runs."""
    out = {}
    for workload in STYLE:
        for n in sizes("strong"):
            run = f"strong_N{n:04d}_"
            repeats = load(run + workload)
            if not repeats:
                continue
            # All parts from one repeat, so that they add up.
            t = split(median_repeat(repeats))
            other = t["other"]
            bar = dict.fromkeys((key for key, _, _ in PARTS), 0.0)
            baseline = load(run + "baseline")
            if not baseline:
                bar["unsplit_other"] = other
            else:
                base = split(median_repeat(baseline))["other"]
                bar["baseline_other"] = min(other, base)
                bar["extra_other"] = other - bar["baseline_other"]
            bar["compute"], bar["write"] = t["compute_step"], t["write_step"]
            bar["setup"] = t["init_writer"] + t["writer_open"]
            out[workload, n] = bar
    return out


COLUMNS = ["total_step", "compute_step", "write_step", "init_writer", "writer_open"]


def check_lengths():
    """Stop if the runs differ in their number of steps: times are sums over
    the steps, so a shorter (or unfinished) run would look faster."""
    lengths = {}
    for kind in ("strong", "weak", "transit"):
        for name in glob.glob(f"summary_{kind}_*.csv"):
            lengths.setdefault(len(pd.read_csv(name)), []).append(name)
    if len(lengths) > 1:
        usual = max(lengths, key=lambda n: len(lengths[n]))
        odd = [f"{f} ({n})" for n, fs in lengths.items() if n != usual for f in fs]
        sys.exit(
            f"Most runs have {usual} steps, these do not; move them away or "
            "reduce them again: " + ", ".join(sorted(odd))
        )


def transit_pairs():
    """{(name, nodes): {"inline <workload>": s, "in transit <workload>": s}}."""
    out = {}
    for name, n, inline in TRANSIT:
        found = {}
        for w in TRANSIT_WORKLOADS:
            there = seconds(f"transit_{name}_N{n:04d}_{w}", "total_step")
            here = seconds(f"{inline}_{w}", "total_step") if inline else None
            if here is not None:
                found["inline " + w] = here
            if there is not None:
                found["in transit " + w] = there
        if any(key.startswith("in transit") for key in found):
            out[name, n] = found
    return out


def save(fig, name):
    fig.savefig(name, dpi=300, bbox_inches="tight")
    plt.close(fig)
    print(f"Wrote {name}")


def draw_scaling(kind, data, ratio_name, ratio_file):
    title = kind.capitalize() + " scaling"
    nodes = sizes(kind)
    for what, ylabel, name in (
        ("seconds", "Time in the step loop (s)", f"paper2_{kind}_time.png"),
        ("ratio", f"{ratio_name} (T on {nodes[0]} nodes / T)", ratio_file),
    ):
        fig, ax = plt.subplots(figsize=(10, 6))
        for w, d in data.items():
            if d[what]:
                ax.plot(
                    list(d[what]),
                    list(d[what].values()),
                    "o-",
                    label=STYLE[w][0],
                    color=STYLE[w][1],
                    linewidth=2,
                )
        if what == "ratio":
            ideal = [n / nodes[0] if kind == "strong" else 1.0 for n in nodes]
            ax.plot(nodes, ideal, "--", color="black", alpha=0.5, label="Ideal")
        ax.set_xscale("log", base=2)
        if kind == "strong":
            ax.set_yscale("log", base=2)
            ax.yaxis.set_major_formatter(lambda v, _: f"{v:g}")
            low, high = ax.get_ylim()
            if sum(low <= tick <= high for tick in ax.get_yticks()) < 2:
                ax.set_yticks(np.linspace(low, high, 5))  # between powers of two
                ax.yaxis.set_major_formatter(lambda v, _: f"{float(f'{v:.3g}'):g}")
        else:
            ax.set_ylim(bottom=0)
        ax.set_xticks(nodes, [str(n) for n in nodes], rotation=45, ha="right")
        ax.minorticks_off()
        ax.set_xlabel("Simulation nodes")
        ax.set_ylabel(ylabel)
        ax.set_title(f"{title}: {'time' if what == 'seconds' else ratio_name.lower()}")
        ax.grid(True, ls="--", alpha=0.5)
        ax.legend()
        save(fig, name)


def draw_heartbeat():
    n = sizes("strong")[-1]
    runs = [(w, load(f"strong_N{n:04d}_{w}")) for w in STYLE]
    runs = [(w, r) for w, r in runs if r]
    rows = (len(runs) + 1) // 2
    fig, axes = plt.subplots(rows, 2, figsize=(14, 3 * rows), squeeze=False)
    axes = axes.flatten()
    for ax, (w, repeats) in zip(axes, runs):
        df = median_repeat(repeats)
        since = df["step"] - df["step"].min()
        if (since >= SKIP_STEPS).any():
            df, since = df[since >= SKIP_STEPS], since[since >= SKIP_STEPS]
        colour = STYLE[w][1]
        ax.fill_between(
            since,
            df["total_step_p25"],
            df["total_step_p75"],
            alpha=0.3,
            color=colour,
            label="Middle half of the ranks",
        )
        ax.plot(since, df["total_step_mean"], color=colour, label="Mean over ranks")
        top = max(df["total_step_mean"].max(), df["total_step_p75"].max())
        ax.set_ylim(0, top * 1.1)
        ax.set_title(STYLE[w][0], loc="left", fontsize=10, fontweight="bold")
        ax.set_xlabel("Steps since the restart")
        ax.set_ylabel("Time per step (s)")
        ax.grid(True, ls="--", alpha=0.4)
        ax.legend(fontsize=8)
    for ax in axes[len(runs) :]:
        ax.remove()
    fig.suptitle(
        f"Time per step on {n} nodes, after the first {SKIP_STEPS} steps\n{ONE_REPEAT}"
    )
    fig.tight_layout()
    save(fig, f"paper2_heartbeat_N{n}.png")


def draw_breakdown(bars):
    fig, ax = plt.subplots(figsize=(max(8, 0.6 * len(bars) + 4), 7))
    x = np.arange(len(bars))
    bottom = np.zeros(len(bars))
    for key, label, colour in PARTS:
        height = np.array([bar[key] for bar in bars.values()])
        if height.any():
            ax.bar(
                x,
                height,
                0.7,
                bottom=bottom,
                label=label,
                color=colour,
                edgecolor="black",
            )
            bottom += height
    names = [f"{STYLE[w][0]}\nN={n}" for w, n in bars]
    ax.set_xticks(x, names, rotation=45, ha="right", fontsize=9)
    ax.set_ylabel("Time, mean over ranks (s)")
    ax.set_title(f"Strong scaling: where the time goes\n{ONE_REPEAT}")
    ax.legend(loc="upper left", bbox_to_anchor=(1, 1))
    save(fig, "paper2_overhead_scaling.png")


def draw_transit(pairs):
    fig, ax = plt.subplots(figsize=(12, 6))
    x = np.arange(len(pairs))
    keys = [f"{p} {w}" for w in TRANSIT_WORKLOADS for p in ("inline", "in transit")]
    for i, key in enumerate(keys):
        place, w = key.rsplit(" ", 1)
        ax.bar(
            x + (i - 2.5) * 0.13,
            [d.get(key, np.nan) for d in pairs.values()],
            0.13,
            label=f"{STYLE[w][0]}, {place}",
            color=STYLE[w][1 if place == "inline" else 2],
            hatch=None if place == "inline" else "//",
        )
    ax.set_xticks(x, [f"{name}\n{n} simulation nodes" for name, n in pairs])
    ax.set_ylabel("Simulation's time in the step loop (s)")
    ax.set_title("Inline and in transit (in transit also uses 1 staging node per 16)")
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1))
    ax.grid(True, axis="y", ls="--", alpha=0.5)
    save(fig, "paper2_transit_comparison.png")


def draw_sweep(sweep):
    fig, ax = plt.subplots(figsize=(10, 6))
    for w, times in sweep.items():
        ax.plot(
            list(times),
            list(times.values()),
            "o-",
            label=STYLE[w][0],
            color=STYLE[w][1],
            linewidth=2.5,
        )
    staging = [n for n, _ in SWEEP]
    ax.set_xticks(staging, [f"{n}\n({4096 / n:.3g}:1)" for n in staging])
    ax.set_xlabel("Staging nodes (simulation nodes per staging node)")
    ax.set_ylabel("Simulation's time in the step loop (s)")
    ax.set_title("In transit on 4096 simulation nodes")
    ax.set_ylim(bottom=0)
    ax.grid(True, ls="--", alpha=0.6)
    ax.legend()
    save(fig, "paper2_transit_sweep_curve.png")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument(
        "--numbers", help="also write the plotted numbers to this JSON file"
    )
    args = ap.parse_args()

    check_lengths()
    if not_plotted():
        print("Not plotted: " + ", ".join(not_plotted()))
    strong, weak = scaling("strong"), scaling("weak")
    bars, pairs = breakdown(), transit_pairs()
    sweep = {}
    for w in TRANSIT_WORKLOADS:
        times = {n: seconds(f"{run}_{w}", "total_step") for n, run in SWEEP}
        times = {n: t for n, t in times.items() if t is not None}
        if times:
            sweep[w] = times
    if not (strong or weak or pairs or sweep):
        sys.exit("No summary_*.csv of a Paper 2 run here; run reduce.sh first.")

    if strong:
        draw_scaling("strong", strong, "Speedup", "paper2_strong_speedup.png")
        draw_heartbeat()
        draw_breakdown(bars)
    if weak:
        draw_scaling("weak", weak, "Efficiency", "paper2_weak_efficiency.png")
    if pairs:
        draw_transit(pairs)
    if sweep:
        draw_sweep(sweep)
    if args.numbers:
        numbers = {
            "strong": strong,
            "weak": weak,
            "breakdown": {f"{w} N={n}": bar for (w, n), bar in bars.items()},
            "transit": {f"{name} N={n}": d for (name, n), d in pairs.items()},
            "sweep": sweep,
        }
        with open(args.numbers, "w") as f:
            json.dump(numbers, f, indent=1)


if __name__ == "__main__":
    main()
