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


def final_image(run_dir, variant):
    images = sorted(glob.glob(os.path.join(run_dir, IMAGE_GLOB[variant])))
    return images, (images[-1] if images else None)


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs01 verdict", argv)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(
        "{0}_{1}".format(NAME, args.variant), "In situ", args, script_dir=HERE
    )
    try:
        run_dir = os.path.abspath(args.run_dir)
        if args.sim_status is not None:
            ctx.assert_true(
                "simulation exited cleanly",
                args.sim_status == 0,
                "exit status {0}; see {1}/simulation.log".format(
                    args.sim_status, run_dir
                ),
            )

        perf = gs_vignette.perf_record(run_dir)
        meta = gs_vignette.read_json(os.path.join(perf, "metadata.json"))
        problem = meta["problem"]
        gs_vignette.record_run_facts(ctx, meta, perf)
        ctx.assert_true(
            "ran on the requested rank count",
            meta["mpi"]["ranks"] == args.ranks,
            "metadata says {0}, asked for {1}".format(meta["mpi"]["ranks"], args.ranks),
        )

        stats = gs_vignette.step_summary(perf, meta["mpi"]["ranks"])
        expected_steps = gs_vignette.expected_output_steps(problem)
        ctx.assert_true(
            "the backend was called every plotgap steps",
            stats["output_steps"] == expected_steps,
            "called on {0}".format(stats["output_steps"]),
        )

        images, last = final_image(run_dir, args.variant)
        ctx.add_metric("images_written", len(images))
        ctx.assert_true(
            "one image per output step",
            len(images) == len(expected_steps),
            "{0} images for {1} output steps".format(len(images), len(expected_steps)),
        )
        blank = [os.path.basename(p) for p in images if gs_vignette.image_is_blank(p)]
        ctx.assert_true(
            "no image is blank", not blank, "blank: {0}".format(blank) if blank else ""
        )

        if last:
            # The final picture is the one compared with the baseline: by then
            # the pattern fills the domain, so a missing block or a seam
            # anywhere shows.
            shutil.copy(last, ctx.image_path("{0}.png".format(ctx.name)))

        if args.reference_run and last:
            _, reference = final_image(
                os.path.abspath(args.reference_run), args.variant
            )
            if reference is None:
                ctx.assert_true(
                    "reference run has a final image", False, args.reference_run
                )
            else:
                # The suite's own image tolerance (0.1% of pixels).
                seam = verify.compare_single_image(
                    reference, last, verify.DEFAULT_IMAGE_TOLERANCE
                )
                ctx.add_metric("seam_check", seam["status"])
                ctx.assert_true(
                    "final image matches the other rank count",
                    not verify.is_image_failure(seam["status"]),
                    "{0} vs {1}: {2} {3}".format(
                        os.path.basename(os.path.dirname(reference)),
                        os.path.basename(run_dir),
                        seam["status"],
                        seam.get("detail", ""),
                    ),
                )

        if last:
            gs_vignette.check_baseline(ctx, verify, HERE, args, last)

        ctx.add_timing("sim_s_per_step", stats["sim_s_per_step"])
        for key, label in (
            ("vis_first_s", "vis_first_step_s"),
            ("vis_s_per_step", "vis_s_per_step"),
        ):
            if stats[key] is not None:
                ctx.add_timing(label, stats[key])
        summary = gs_vignette.read_json(os.path.join(perf, "summary.json"))
        ctx.add_timing("loop_wall_s", summary["loop_wall_s"])
        ctx.notes.append("image bytes: {0}".format(gs_vignette.files_bytes(images)))
        if stats["vis_s_per_step"] is not None:
            ctx.log(
                "simulation {0:.2f} ms/step; picture {1:.1f} ms each after a "
                "first of {2:.2f} s".format(
                    1e3 * stats["sim_s_per_step"],
                    1e3 * stats["vis_s_per_step"],
                    stats["vis_first_s"],
                )
            )
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
