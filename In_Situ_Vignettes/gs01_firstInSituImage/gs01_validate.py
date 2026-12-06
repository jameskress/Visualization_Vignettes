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
# Run by run_local.sh and the site .sbat scripts after the simulations of
# one rank count, judging every variant at once:
#
#   python3 gs01_validate.py --ranks 2 \
#       --run ascent=output/runs/ascent_np2 --run catalyst=output/runs/catalyst_np2 \
#       [--reference-run ascent=output/runs/ascent_np1 ...]
#
# It writes one results JSON, gs01_firstInSituImage_results.json (the name
# the harness looks for), with assertions and metrics prefixed by variant,
# the final pictures as gs01_firstInSituImage_<variant>.png, and the timings
# in gs01_firstInSituImage_insitu_timing.csv (never gated).
#
# Author: James Kress, <james@jameskress.com>

import os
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
    ctx = vignette_common.VignetteContext(NAME, "In situ", args, script_dir=HERE)
    try:
        rows = []
        for variant in sorted(args.runs):
            if variant not in IMAGE_GLOB:
                raise ValueError("gs01 has an ascent and a catalyst variant only")
            run = gs_vignette.judge_run(ctx, args, variant)
            images, last = gs_vignette.judge_images(
                ctx, variant, run["run_dir"], IMAGE_GLOB[variant], len(run["expected"])
            )
            # The final picture is the one compared with the baseline: by then
            # the pattern fills the domain, so a missing block or a seam
            # anywhere shows.
            gs_vignette.judge_final_image(
                ctx, verify, HERE, args, variant, last, IMAGE_GLOB[variant]
            )
            rows.append(
                gs_vignette.timing_row(run, args.ranks, gs_vignette.files_bytes(images))
            )
            gs_vignette.log_cost(ctx, run)
        gs_vignette.write_timings(ctx, rows)
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
