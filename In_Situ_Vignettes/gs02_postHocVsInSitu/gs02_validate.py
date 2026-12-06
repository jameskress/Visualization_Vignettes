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
# Run by run_local.sh and the site .sbat scripts after each run:
#
#   python3 gs02_validate.py --variant pvti --run-dir output/runs/pvti_np2 --ranks 2
#   python3 gs02_validate.py --variant catalyst --run-dir output/runs/catalyst_np2 \
#       --ranks 2 --posthoc-run output/runs/pvti_np2
#
# Author: James Kress, <james@jameskress.com>

import glob
import os
import shutil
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


def add_options(group):
    group.add_argument(
        "--posthoc-run",
        default=None,
        help="catalyst only: the pvti run on the same rank count, to compare "
        "pictures and costs with",
    )


def data_bytes(run_dir):
    total = 0
    for path in glob.glob(os.path.join(run_dir, DATA_GLOB)):
        total += (
            gs_vignette.tree_bytes(path)
            if os.path.isdir(path)
            else os.path.getsize(path)
        )
    return total


def posthoc_costs(run_dir):
    """Bytes and seconds for a pvti run: what the simulation wrote, how long
    writing took, how long pvbatch took, and the time to every picture."""
    perf = gs_vignette.perf_record(run_dir)
    summary = gs_vignette.read_json(os.path.join(perf, "summary.json"))
    launch = gs_vignette.read_json(os.path.join(run_dir, "posthoc_launch.json"))
    write_s = summary["timers"]["write_step"]["total_s"]["max"]
    return {
        "bytes": data_bytes(run_dir),
        "write_s": write_s,
        "posthoc_s": launch["wall_s"],
        "picture_s": summary["loop_wall_s"] + launch["wall_s"],
    }


def insitu_costs(run_dir, images):
    perf = gs_vignette.perf_record(run_dir)
    summary = gs_vignette.read_json(os.path.join(perf, "summary.json"))
    return {
        "bytes": gs_vignette.files_bytes(images),
        "write_s": summary["timers"]["write_step"]["total_s"]["max"],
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
        "{0:<34}{1:>14.2f}{2:>14.2f}".format(
            "in the simulation's output calls, s", posthoc["write_s"], insitu["write_s"]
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


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs02 verdict", argv, extend=add_options)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(
        "{0}_{1}".format(NAME, args.variant), "In situ", args, script_dir=HERE
    )
    try:
        if args.variant == "ascent":
            raise ValueError("gs02 has a pvti (post hoc) and a catalyst variant only")
        run = gs_vignette.judge_run(ctx, args)
        run_dir = run["run_dir"]
        expected = run["expected"]

        if args.variant == "pvti":
            indexes = glob.glob(os.path.join(run_dir, "gs-*.pvti"))
            ctx.add_metric("data_files_written", len(indexes))
            ctx.assert_true(
                "one .pvti file per output step",
                len(indexes) == len(expected),
                "{0} files for {1} output steps".format(len(indexes), len(expected)),
            )
            launch_path = os.path.join(run_dir, "posthoc_launch.json")
            launch = (
                gs_vignette.read_json(launch_path)
                if os.path.isfile(launch_path)
                else None
            )
            ctx.assert_true(
                "pvbatch read the files and exited cleanly",
                launch is not None and launch["status"] == 0,
                "see {0}/posthoc.log".format(run_dir)
                if launch
                else "pvbatch did not run (the simulation failed?)",
            )

        images, last = gs_vignette.judge_images(
            ctx, run_dir, IMAGE_GLOB[args.variant], len(expected)
        )
        if last:
            shutil.copy(last, ctx.image_path("{0}.png".format(ctx.name)))
            gs_vignette.check_baseline(ctx, verify, HERE, args, last)
        if args.reference_run:
            reference = sorted(
                glob.glob(os.path.join(args.reference_run, IMAGE_GLOB[args.variant]))
            )
            gs_vignette.compare_final(
                ctx,
                verify,
                "final image matches the other rank count",
                reference[-1] if reference else None,
                last,
            )

        if args.variant == "pvti":
            costs = posthoc_costs(run_dir)
            ctx.add_timing("posthoc_wall_s", costs["posthoc_s"])
        else:
            costs = insitu_costs(run_dir, images)
        ctx.add_timing("time_to_pictures_s", costs["picture_s"])
        ctx.notes.append("bytes_written: {0}".format(costs["bytes"]))

        if args.variant == "catalyst" and args.posthoc_run:
            posthoc_dir = os.path.abspath(args.posthoc_run)
            posthoc_images = sorted(
                glob.glob(os.path.join(posthoc_dir, IMAGE_GLOB["pvti"]))
            )
            # The headline check: the same pipeline on the same data draws
            # the same picture whether it reads files or the live simulation.
            gs_vignette.compare_final(
                ctx,
                verify,
                "in situ and post hoc pictures match",
                posthoc_images[-1] if posthoc_images else None,
                last,
            )
            report(ctx, posthoc_costs(posthoc_dir), costs)
        gs_vignette.log_cost(ctx, run["stats"])
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
