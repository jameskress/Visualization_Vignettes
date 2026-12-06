#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs01_firstInSituImage -- the verdict
#
# WHAT YOU WILL LEARN
#
#   - How a simulation with an in situ backend makes its pictures while it
#     runs: Gray-Scott hands its grid to Ascent or ParaView Catalyst every
#     `plotgap` steps, and the backend draws one image each time. No data
#     file is written; the image is the output.
#   - The two halves of an in situ setup: a settings file for the
#     simulation (which backend, how often) and an actions file for the
#     backend (what to draw): gs01_actions.yaml for Ascent,
#     gs01_catalyst.py for Catalyst.
#   - What in situ costs: the simulation's own performance log separates
#     the time spent computing from the time spent in the backend, and the
#     first picture (when the backend builds its pipeline) from the rest.
#
# WHY IT IS TESTED
#
#   This is the smallest complete in situ run on each site's stack. It
#   fails when the simulation exits non-zero, when the backend draws
#   nothing or draws on the wrong steps, or (with --reference-run) when the
#   final picture on one rank count differs from another's: a seam, crack
#   or missing piece at a rank boundary shows as differing pixels. The
#   final image is copied into the output directory, where the harness
#   compares it with the blessed baseline like any vignette's image.
#
# Run by run_local.sh and the site .sbat scripts after the simulation:
#
#   python3 gs01_validate.py --variant ascent --run-dir output/ascent_np2 \
#       --ranks 2 [--reference-run output/ascent_np1]
#
# Author: James Kress, <james@jameskress.com>

import glob
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import gs_vignette  # noqa: E402

NAME = "gs01_firstInSituImage"
# The picture both variants draw at each output step.
IMAGE_GLOB = {"ascent": "gs01_ascent_*.png", "catalyst": "gs01_catalyst_*.png"}


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs01 verdict", argv)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(
        "{0}_{1}".format(NAME, args.variant), "In situ", args, script_dir=HERE
    )
    try:
        run = gs_vignette.judge_run(ctx, args)
        images, last = gs_vignette.judge_images(
            ctx, run["run_dir"], IMAGE_GLOB[args.variant], len(run["expected"])
        )
        if last:
            # The final picture is the one compared with the baseline: by then
            # the pattern fills the domain, so a missing block or a seam
            # anywhere shows.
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
                metric="seam_check",
            )
        ctx.notes.append("image bytes: {0}".format(gs_vignette.files_bytes(images)))
        gs_vignette.log_cost(ctx, run["stats"])
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
