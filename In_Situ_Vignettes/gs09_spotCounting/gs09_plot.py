#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs09_spotCounting -- plot the number of spots over the run
#
# The point of an analysis in situ is a table small enough to plot anywhere.
# The line is the count made in situ, the circles the recount from files:
#
#   python3 gs09_plot.py --catalyst output/runs/catalyst_np4 \
#       --pvti output/runs/pvti_np4 --output gs09_spots.png
#
# Needs matplotlib. The verdict does not need this picture.
#
# Author: James Kress, <james@jameskress.com>

import argparse
import csv
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e1e0d9"
LINE, RECOUNT = "#2a78d6", "#eb6834"


def main():
    parser = argparse.ArgumentParser(description="Plot the spots over the run.")
    parser.add_argument("--catalyst", required=True, help="an in situ run's directory")
    parser.add_argument("--pvti", help="a recount run's directory (optional)")
    parser.add_argument("--output", default="gs09_spots.png")
    args = parser.parse_args()

    with open(os.path.join(args.catalyst, "gs09_spots.csv"), newline="") as handle:
        rows = [(int(r["step"]), int(r["spots"])) for r in csv.DictReader(handle)]

    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=150)
    ax.plot(
        *zip(*rows),
        color=LINE,
        linewidth=2,
        label="counted in situ, every {0} steps".format(rows[1][0] - rows[0][0]),
    )
    if args.pvti:
        with open(os.path.join(args.pvti, "gs09_recount.json")) as handle:
            sizes = json.load(handle)["sizes"]
        steps = sorted(int(s) for s in sizes)
        ax.plot(
            steps,
            [len(sizes[str(s)]) for s in steps],
            "o",
            clip_on=False,
            zorder=3,
            color=RECOUNT,
            markersize=8,
            markeredgecolor="white",
            markeredgewidth=1.5,
            label="recounted from saved files",
        )
        ax.legend(frameon=False, labelcolor=INK, loc="upper left")
    ax.set_xlabel("simulation step", color=MUTED)
    ax.set_ylabel("spots in the grid", color=MUTED)
    ax.set_title(
        "Number of spots in the Gray-Scott pattern", loc="left", color=INK, fontsize=12
    )
    step, spots = rows[-1]
    ax.annotate(
        "{0:,}".format(spots),
        (step, spots),
        xytext=(8, -4),
        textcoords="offset points",
        color=INK,
    )
    ax.set_xlim(0, step * 1.06)
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=MUTED, length=0, pad=9)  # clear of the circle at 0
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    fig.tight_layout()
    fig.savefig(args.output, metadata={"Software": None})


if __name__ == "__main__":
    main()
