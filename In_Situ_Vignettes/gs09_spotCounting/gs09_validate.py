#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs09_spotCounting -- the verdict
#
# WHAT YOU WILL LEARN
#
#   - How to measure in situ instead of drawing: ParaView's Threshold and
#     Connectivity filters find the spots of the Gray-Scott pattern while the
#     simulation runs, and a small CSV table is all that is saved.
#   - Why adding up each rank's count is wrong: a spot cut by a rank boundary
#     is counted on both sides. The spots have to be matched between ranks,
#     and the parts of each one added up.
#   - How to check an analysis that ran in situ: count again, another way,
#     from the full field saved at a few steps.
#
# WHY IT IS TESTED
#
#   It runs Threshold, RemoveGhostInformation and the parallel Connectivity
#   filter inside a live simulation on each site's stack, and fails when an
#   output step has no row, when a table's totals do not add up, when the
#   number or the sizes of the spots differ from the recount, or when any row
#   differs from another rank count's.
#
# Run by run_local.sh and the site .sbat scripts after both runs of one rank
# count, judging them together:
#
#   python3 gs09_validate.py --ranks 2 \
#       --run catalyst=output/runs/catalyst_np2 --run pvti=output/runs/pvti_np2 \
#       [--reference-run catalyst=output/runs/catalyst_np1]
#
# One results JSON (gs09_spotCounting_results.json) for both runs, costs in
# gs09_spotCounting_insitu_timing.csv. There is no picture to compare.
#
# Author: James Kress, <james@jameskress.com>

import csv
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import gs_vignette  # noqa: E402

NAME = "gs09_spotCounting"
VARIANTS = ("catalyst", "pvti")
SPOTS_CSV = "gs09_spots.csv"
SIZES_CSV = "gs09_sizes.csv"
RECOUNT = "gs09_recount.json"
# v at or above this is inside a spot: gs09_catalyst.py's and gs09_posthoc.py's
THRESHOLD = 0.25


def read_spots(run_dir):
    """[{"step": n, "spots": n, ...}], one per row of gs09_spots.csv, in the
    file's order. The mean stays text: it is empty when there is no spot."""
    with open(os.path.join(run_dir, SPOTS_CSV), newline="") as handle:
        return [
            {k: v if k == "mean_cells" else int(v) for k, v in row.items()}
            for row in csv.DictReader(handle)
        ]


def read_sizes(run_dir):
    """{step: {cells in a spot: how many spots of that size}}."""
    steps = {}
    with open(os.path.join(run_dir, SIZES_CSV), newline="") as handle:
        for row in csv.DictReader(handle):
            sizes = steps.setdefault(int(row["step"]), {})
            cells = int(row["cells"])
            sizes[cells] = sizes.get(cells, 0) + int(row["spots"])
    return steps


def read_recount(record):
    """The recount's sizes in the same form as read_sizes."""
    steps = {}
    for step, spots in record["sizes"].items():
        sizes = steps.setdefault(int(step), {})
        for cells in spots:
            sizes[cells] = sizes.get(cells, 0) + 1
    return steps


def does_not_add_up(row, sizes):
    """What is wrong between a step's row and its sizes, or ""."""
    spots = sum(sizes.values())
    cells = sum(size * n for size, n in sizes.items())
    largest = max(sizes, default=0)
    mean = "{0:.3f}".format(cells / spots) if spots else ""
    found = (row["spots"], row["cells"], row["largest_cells"], row["mean_cells"])
    if found != (spots, cells, largest, mean):
        return "step {0}: the row says {1}, the sizes {2}".format(
            row["step"], found, (spots, cells, largest, mean)
        )
    # Each spot is on at least one rank, so the per-rank counts add up to at
    # least the number of spots.
    if row["pieces"] < row["spots"]:
        return "step {0}: {1} spots in only {2} pieces".format(
            row["step"], row["spots"], row["pieces"]
        )
    return ""


def differing_steps(ours, theirs, steps):
    """The steps on which two {step: sizes} differ, as text."""
    out = []
    for step in steps:
        a, b = ours.get(step, {}), theirs.get(step, {})
        if a == b:
            continue
        found, other = (
            "{0} spots of {1} cells".format(
                sum(sizes.values()), sum(size * n for size, n in sizes.items())
            )
            for sizes in (a, b)
        )
        if found != other:
            out.append("step {0}: {1}, not {2}".format(step, found, other))
            continue
        size = min(s for s in set(a) | set(b) if a.get(s) != b.get(s))
        out.append(
            "step {0}: {1} in both, but the number with {2} cell(s) is {3}, "
            "not {4}".format(step, found, size, a.get(size, 0), b.get(size, 0))
        )
    return out


def shown(problems):
    more = len(problems) - 3
    return "; ".join(problems[:3]) + ("; and {0} more".format(more) if more > 0 else "")


def judge_counts(ctx, args, run):
    """The checks on the in situ tables. Returns (rows, sizes)."""
    run_dir, expected = run["run_dir"], run["expected"]
    rows, sizes = read_spots(run_dir), read_sizes(run_dir)
    ctx.assert_true(
        "catalyst: one row for each output step, in order",
        [row["step"] for row in rows] == expected,
        "rows for steps {0}".format([row["step"] for row in rows]),
    )
    wrong = [does_not_add_up(row, sizes.get(row["step"], {})) for row in rows]
    # Sizes for a step that has no row would otherwise go unnoticed.
    wrong += [
        "step {0}: sizes, but no row".format(step)
        for step in sorted(set(sizes) - {row["step"] for row in rows})
    ]
    wrong = [text for text in wrong if text]
    ctx.assert_true(
        "catalyst: each step's count, total, mean and largest match its spot sizes",
        not wrong,
        shown(wrong),
    )
    if rows:
        # Deterministic for these settings: the fields are the same on any
        # rank count, and so is the count.
        for key in ("spots", "cells", "largest_cells"):
            ctx.add_metric("final_{0}".format(key), rows[-1][key])
    ctx.assert_true(
        "catalyst: the pattern has split into many spots by the last step",
        bool(rows) and rows[-1]["spots"] > 100,
        "{0} spots".format(rows[-1]["spots"] if rows else "no"),
    )
    reference = args.reference_runs.get("catalyst")
    if reference:
        judge_reference(ctx, reference, rows, sizes)
    return rows, sizes


def judge_reference(ctx, reference, rows, sizes):
    """The same spots on another rank count, on every step."""
    label = "catalyst: the same spots on every step as on the other rank count"
    try:
        other, other_sizes = read_spots(reference), read_sizes(reference)
    except OSError as exc:
        ctx.assert_true(label, False, str(exc))
        return
    steps = sorted({row["step"] for row in rows} | {row["step"] for row in other})
    differ = differing_steps(sizes, other_sizes, steps)
    ctx.assert_true(
        label,
        [r["step"] for r in rows] == [r["step"] for r in other] and not differ,
        shown(differ) or "steps {0} and {1}".format(len(rows), len(other)),
    )


def judge_recount(ctx, run, insitu_expected, rows, sizes):
    """The recount from files: it ran, on every saved step, and agrees with
    the in situ rows and sizes (None when there are none)."""
    run_dir, expected = run["run_dir"], run["expected"]
    launch_path = os.path.join(run_dir, "posthoc_launch.json")
    launch = gs_vignette.read_json(launch_path) if os.path.isfile(launch_path) else None
    if not ctx.assert_true(
        "pvti: the recount ran and exited cleanly",
        launch is not None
        and launch["status"] == 0
        and os.path.isfile(os.path.join(run_dir, RECOUNT)),
        "see {0}/posthoc.log".format(run_dir)
        if launch
        else "pvbatch did not run (the simulation failed?)",
    ):
        return
    record = gs_vignette.read_json(os.path.join(run_dir, RECOUNT))
    ctx.assert_true(
        "pvti: the recount used the same threshold",
        record["threshold"] == THRESHOLD,
        "recount {0}, in situ {1}".format(record["threshold"], THRESHOLD),
    )
    recount = read_recount(record)
    ctx.assert_true(
        "pvti: every saved step was recounted",
        sorted(recount) == expected,
        "recounted {0}, saved {1}".format(sorted(recount), expected),
    )
    if sizes is None:
        return
    both = [step for step in expected if step in insitu_expected]
    differ = differing_steps(sizes, recount, both)
    ctx.assert_true(
        "in situ and recounted from files: the same number of spots, of the same sizes",
        bool(both) and not differ,
        shown(differ) if differ else "{0} steps compared: {1}".format(len(both), both),
    )
    ours = {row["step"]: row["pieces"] for row in rows}
    pieces = {int(step): n for step, n in record["pieces"].items()}
    wrong = [
        "step {0}: {1}, not {2}".format(step, ours.get(step), pieces.get(step))
        for step in both
        if step not in ours or ours[step] != pieces.get(step)
    ]
    ctx.assert_true(
        "in situ and recounted from files: the same per-rank counts, added up",
        bool(both) and not wrong,
        shown(wrong),
    )


def report(ctx, rows, ranks):
    """The lesson in numbers: the count, and what per-rank counts add up to."""
    if not rows:
        return
    ctx.log("")
    ctx.log(
        "{0:>6}{1:>8}{2:>18}{3:>16}".format(
            "step", "spots", "per-rank counts", "cells per spot"
        )
    )
    ctx.log("{0:>32}".format("added up"))
    for row in rows[:: max(1, (len(rows) - 1) // 6)]:
        ctx.log(
            "{0:>6}{1:>8}{2:>18}{3:>16}".format(
                row["step"], row["spots"], row["pieces"], row["mean_cells"] or "-"
            )
        )
    last = rows[-1]
    ctx.log(
        "On {0} rank(s), adding up each rank's own count gives {1} spots at step "
        "{2}; there are {3}.".format(ranks, last["pieces"], last["step"], last["spots"])
    )
    ctx.log("")


def saved_bytes(run_dir):
    """What the pvti run wrote: a .pvti file per step and a directory of
    per-rank pieces beside it."""
    return sum(
        gs_vignette.tree_bytes(path) if os.path.isdir(path) else os.path.getsize(path)
        for path in glob.glob(os.path.join(run_dir, "gs-*"))
    )


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs09 verdict", argv)
    vignette_common, _ = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(NAME, "In situ", args, script_dir=HERE)
    try:
        # A count that nothing checked would pass without the recount.
        if set(args.runs) != set(VARIANTS):
            raise ValueError(
                "gs09 judges a catalyst (in situ count) and a pvti (recount) "
                "run together; got {0}".format(", ".join(sorted(args.runs)))
            )
        insitu = gs_vignette.judge_run(ctx, args, "catalyst")
        try:
            rows, sizes = judge_counts(ctx, args, insitu)
        except OSError as exc:
            # No table: say so, and still judge the other run.
            rows, sizes = [], None
            ctx.assert_true("catalyst: the spots were counted", False, str(exc))
        files = gs_vignette.judge_run(ctx, args, "pvti")
        judge_recount(ctx, files, insitu["expected"], rows, sizes)

        report(ctx, rows, args.ranks)
        tables = gs_vignette.files_bytes(
            os.path.join(insitu["run_dir"], name) for name in (SPOTS_CSV, SIZES_CSV)
        )
        written = saved_bytes(files["run_dir"])
        for run in (insitu, files):
            gs_vignette.log_cost(ctx, run)
        if tables and files["expected"]:
            ctx.log(
                "the counts of {0} steps are {1:.1f} kB; u and v of one step are "
                "{2:.0f} kB".format(
                    len(rows), tables / 1e3, written / len(files["expected"]) / 1e3
                )
            )
        gs_vignette.write_timings(
            ctx,
            [
                gs_vignette.timing_row(insitu, args.ranks, tables),
                gs_vignette.timing_row(files, args.ranks, written),
            ],
        )
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
