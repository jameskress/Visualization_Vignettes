#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs02_postHocVsInSitu -- the verdict
#
# WHAT YOU WILL LEARN
#
#   - The two ways to get pictures out of a simulation. Post hoc: write the
#     fields to files every N steps, then read them back and draw with
#     pvbatch. In situ: hand the fields to Catalyst while the simulation
#     runs, and write only the pictures.
#   - That the same ParaView pipeline (gs02_pipeline.py) serves both: a
#     Catalyst script is an ordinary ParaView script whose input is the
#     simulation instead of a file reader. The two pictures are the same.
#   - What each way costs, in numbers: bytes written to disk, time spent
#     writing them, and the time from starting the run to having every
#     picture.
#
# WHY IT IS TESTED
#
#   It runs the miniapp's file writer, the .pvti reader in pvbatch and
#   Catalyst on each site's stack, and fails when a step's file or picture
#   is missing or blank, when the post hoc and in situ final pictures differ
#   (a reader or writer that loses ghost information shows as seams on one
#   side only), when the final picture differs from another rank count's or
#   from the baseline.
#
# Run by run_local.sh and the site .sbat scripts after both ways' runs of
# one rank count, judging them together:
#
#   python3 gs02_validate.py --ranks 2 \
#       --run pvti=output/runs/pvti_np2 --run catalyst=output/runs/catalyst_np2 \
#       [--reference-run pvti=output/runs/pvti_np1 ...]
#
# Author: James Kress, <james@jameskress.com>

import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import gs_vignette  # noqa: E402

NAME = "gs02_postHocVsInSitu"
# The pictures each half draws, one per output step.
IMAGE_GLOB = {"pvti": "gs02_posthoc_*.png", "catalyst": "gs02_catalyst_*.png"}
# What the simulation writes in the post hoc half: a .pvti index per step
# and a directory of per-rank .vti pieces beside it.
DATA_GLOB = "gs-*"


def data_bytes(run_dir):
    total = 0
    for path in glob.glob(os.path.join(run_dir, DATA_GLOB)):
        total += (
            gs_vignette.tree_bytes(path)
            if os.path.isdir(path)
            else os.path.getsize(path)
        )
    return total


def write_time(run):
    """The simulation's time in its output calls, or None when the step log
    is incomplete: then it sums only some of the calls (as timing_row)."""
    return run["stats"]["vis_total_s"] if run["complete"] else None


def seconds(value):
    """A cost-table cell: '-' for a time that is not known."""
    return "{0:.2f}".format(value) if value is not None else "-"


def posthoc_costs(run, launch):
    """Bytes and seconds for a pvti run: what the simulation wrote, how long
    writing took, how long pvbatch took, and the time to every picture.
    None when pvbatch did not run or failed (its check has already failed):
    the pictures were not all drawn, so there is no time to every picture."""
    if launch is None or launch.get("status") != 0:
        return None
    summary = run["summary"]
    return {
        "bytes": data_bytes(run["run_dir"]),
        "write_s": write_time(run),
        "posthoc_s": launch["wall_s"],
        "picture_s": summary["loop_wall_s"] + launch["wall_s"],
    }


def insitu_costs(run, images):
    summary = run["summary"]
    return {
        "bytes": gs_vignette.files_bytes(images),
        "write_s": write_time(run),
        "posthoc_s": 0.0,
        "picture_s": summary["loop_wall_s"],
    }


def report(ctx, posthoc, insitu):
    """The lesson in numbers, side by side."""
    ctx.log("")
    ctx.log("{0:<34}{1:>14}{2:>14}".format("", "post hoc", "in situ"))
    ctx.log(
        "{0:<34}{1:>14.1f}{2:>14.1f}".format(
            "written to disk, MB", posthoc["bytes"] / 1e6, insitu["bytes"] / 1e6
        )
    )
    ctx.log(
        "{0:<34}{1:>14}{2:>14}".format(
            "in the simulation's output calls, s",
            seconds(posthoc["write_s"]),
            seconds(insitu["write_s"]),
        )
    )
    ctx.log(
        "{0:<34}{1:>14.2f}{2:>14}".format(
            "pvbatch afterwards, s", posthoc["posthoc_s"], "-"
        )
    )
    ctx.log(
        "{0:<34}{1:>14.2f}{2:>14.2f}".format(
            "start to every picture, s", posthoc["picture_s"], insitu["picture_s"]
        )
    )
    ctx.log("")


def judge_variant(ctx, verify, args, variant):
    """Every check of one way's run. Returns (run, final picture, costs)."""
    run = gs_vignette.judge_run(ctx, args, variant)
    run_dir, expected = run["run_dir"], run["expected"]
    launch = None
    if variant == "pvti":
        indexes = glob.glob(os.path.join(run_dir, "gs-*.pvti"))
        ctx.add_metric("pvti_data_files_written", len(indexes))
        ctx.assert_true(
            "pvti: one .pvti file per output step",
            len(indexes) == len(expected),
            "{0} files for {1} output steps".format(len(indexes), len(expected)),
        )
        gs_vignette.judge_file_steps(
            ctx, "pvti: a .pvti file for each output step", indexes, expected
        )
        launch_path = os.path.join(run_dir, "posthoc_launch.json")
        launch = (
            gs_vignette.read_json(launch_path) if os.path.isfile(launch_path) else None
        )
        ctx.assert_true(
            "pvti: pvbatch read the files and exited cleanly",
            launch is not None and launch["status"] == 0,
            "see {0}/posthoc.log".format(run_dir)
            if launch
            else "pvbatch did not run (the simulation failed?)",
        )
    images, last = gs_vignette.judge_images(
        ctx, variant, run_dir, IMAGE_GLOB[variant], expected
    )
    gs_vignette.judge_final_image(
        ctx, verify, HERE, args, variant, last, IMAGE_GLOB[variant]
    )
    costs = (
        posthoc_costs(run, launch) if variant == "pvti" else insitu_costs(run, images)
    )
    gs_vignette.log_cost(ctx, run)
    return run, last, costs


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs02 verdict", argv)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(NAME, "In situ", args, script_dir=HERE)
    try:
        rows, finals, costs = [], {}, {}
        # The lesson is the comparison, so a verdict on one way alone would
        # pass without it.
        if set(args.runs) != set(IMAGE_GLOB):
            raise ValueError(
                "gs02 judges a pvti (post hoc) and a catalyst run together; "
                "got {0}".format(", ".join(sorted(args.runs)))
            )
        for variant in sorted(args.runs):
            run, finals[variant], costs[variant] = judge_variant(
                ctx, verify, args, variant
            )
            written = (
                costs[variant]["bytes"]
                if costs[variant]
                else data_bytes(run["run_dir"])
            )
            rows.append(gs_vignette.timing_row(run, args.ranks, written))
        if "pvti" in finals and "catalyst" in finals:
            # The headline check: the same pipeline on the same data draws the
            # same picture whether it reads files or the live simulation.
            gs_vignette.compare_final(
                ctx,
                verify,
                "in situ and post hoc pictures match",
                finals["pvti"],
                finals["catalyst"],
            )
        if costs.get("pvti") and costs.get("catalyst"):
            report(ctx, costs["pvti"], costs["catalyst"])
            # The rest of the lesson in numbers. Not in the timing CSV, whose
            # columns are the same for every gs vignette.
            ctx.notes.append(
                "post hoc: pvbatch {0:.2f} s; start to every picture {1:.2f} s "
                "(in situ {2:.2f} s)".format(
                    costs["pvti"]["posthoc_s"],
                    costs["pvti"]["picture_s"],
                    costs["catalyst"]["picture_s"],
                )
            )
        gs_vignette.write_timings(ctx, rows)
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
