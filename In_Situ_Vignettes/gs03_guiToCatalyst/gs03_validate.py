#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs03_guiToCatalyst -- the verdict
#
# WHAT YOU WILL LEARN
#
#   - How to make a Catalyst script without writing one: build the pipeline
#     in the ParaView GUI on one saved step of the simulation, add an
#     extractor (what to write, and how often), and File > Save Catalyst
#     State. The exported script runs inside the simulation unchanged.
#   - Why the reader must be renamed to the simulation's channel ("grid"):
#     in situ, ParaView replaces the source of that name with the live data,
#     and every filter below it runs on that data instead of the file.
#   - What one file in the GUI cannot show: rank boundaries. The pipeline
#     needs the Ghost Cells filter, though the GUI picture looks the same
#     without it; in situ on several ranks the surface would crack.
#   - That an exported script and a hand-written one are the same thing:
#     this vignette draws gs01's Catalyst picture, and must match it.
#
# WHY IT IS TESTED
#
#   Two scripts drive the simulation: gs03_catalyst.py, exported once and
#   checked in (the `catalyst` variant), and a script this site's ParaView
#   exports from the saved state just before the run (the `export`
#   variant), so a ParaView whose export no longer works, or no longer
#   gives the same picture, fails here. Each run must exit cleanly and draw
#   one image per output step; the final pictures must match each other,
#   gs01's hand-written script's baseline, this vignette's baseline, and
#   (with --reference-run) the same variant's picture on another rank count,
#   where a missing Ghost Cells filter shows as cracks.
#
# Run by run_local.sh and the site .sbat scripts after the simulations of
# one rank count, judging both variants at once:
#
#   python3 gs03_validate.py --ranks 2 \
#       --run catalyst=output/runs/catalyst_np2 --run export=output/runs/export_np2 \
#       [--reference-run catalyst=output/runs/catalyst_np1 ...]
#
# It writes one results JSON, gs03_guiToCatalyst_results.json (the name the
# harness looks for), with assertions and metrics prefixed by variant, the
# final pictures as gs03_guiToCatalyst_<variant>.png, and the timings in
# gs03_guiToCatalyst_insitu_timing.csv (never gated).
#
# Author: James Kress, <james@jameskress.com>

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import gs_vignette  # noqa: E402

NAME = "gs03_guiToCatalyst"
# Both variants run a script whose PNG extractor writes these.
IMAGE_GLOB = "gs03_catalyst_*.png"
VARIANTS = ("catalyst", "export")
# The checked-in export, and gs01's baselines: the picture this vignette's
# GUI-made script must reproduce.
CHECKED_IN_SCRIPT = os.path.join(HERE, "gs03_catalyst.py")
GS01_BASELINES = os.path.join(
    os.path.dirname(HERE), "gs01_firstInSituImage", "Testing", "Baseline"
)
GS01_IMAGE = "gs01_firstInSituImage_catalyst.png"


def judge_export(ctx, run_dir):
    """The export variant's first step: did this ParaView write a Catalyst
    script from the saved state? Its own assertion, so a failed export is
    named as one rather than as a simulation that never ran."""
    name = "export: ParaView exported a Catalyst script from the saved state"
    record = os.path.join(run_dir, gs_vignette.EXPORT_RECORD)
    if not os.path.isfile(record):
        return ctx.assert_true(
            name, False, "no {0} in {1}".format(gs_vignette.EXPORT_RECORD, run_dir)
        )
    launch = gs_vignette.read_json(record)
    # The script in the run directory as it is now: the record's path is
    # where it was written, and the directory may have moved since.
    script = os.path.join(run_dir, "gs03_catalyst.py")
    ok = (
        launch.get("status") == 0
        and bool(launch.get("script"))
        and os.path.isfile(script)
    )
    if ok:
        ctx.log("export took {0:.1f} s".format(launch.get("wall_s") or 0.0))
        detail = ""
    elif launch.get("error"):
        detail = launch["error"]
    else:
        detail = "exit status {0}, script {1}; see {2}".format(
            launch.get("status"),
            script if os.path.isfile(script) else "not written",
            os.path.join(run_dir, "export.log"),
        )
    return ctx.assert_true(name, ok, detail)


def note_script_difference(ctx, exported, checked_in):
    """Note whether this site's export is the checked-in script, line for
    line. A note, not an assertion: the pictures are the test, and a newer
    ParaView may write the same pipeline differently."""
    with open(exported) as handle:
        here = handle.read().splitlines()
    with open(checked_in) as handle:
        kept = handle.read().splitlines()
    if here == kept:
        ctx.notes.append(
            "export: the script exported here is the same as gs03_catalyst.py"
        )
        return True
    line = next(
        (i for i, (a, b) in enumerate(zip(here, kept)) if a != b),
        min(len(here), len(kept)),
    )
    ctx.notes.append(
        "export: the script exported here differs from gs03_catalyst.py from "
        "line {0} ({1!r} here); the pictures decide".format(
            line + 1, here[line] if line < len(here) else "end of file"
        )
    )
    return False


def gs01_baseline(machine, root=GS01_BASELINES):
    """gs01's Catalyst baseline: the machine's own first, as check_baseline
    looks for a vignette's own. None when there is none. Always the checked-
    out gs01 baselines: VV_BASELINE_DIR (a baseline set from another git
    ref, test_suite.py --baseline-ref) names this vignette's set only."""
    candidates = [os.path.join(root, machine, GS01_IMAGE)] if machine else []
    candidates.append(os.path.join(root, GS01_IMAGE))
    return next((c for c in candidates if os.path.isfile(c)), None)


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs03 verdict", argv)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(NAME, "In situ", args, script_dir=HERE)
    try:
        rows, finals = [], {}
        for variant in sorted(args.runs):
            if variant not in VARIANTS:
                raise ValueError("gs03 has a catalyst and an export variant only")
            if variant == "export":
                if not judge_export(ctx, args.runs[variant]):
                    continue  # no script, so no simulation to judge
                note_script_difference(
                    ctx,
                    os.path.join(args.runs[variant], "gs03_catalyst.py"),
                    CHECKED_IN_SCRIPT,
                )
            run = gs_vignette.judge_run(ctx, args, variant)
            images, last = gs_vignette.judge_images(
                ctx, variant, run["run_dir"], IMAGE_GLOB, run["expected"]
            )
            gs_vignette.judge_final_image(
                ctx, verify, HERE, args, variant, last, IMAGE_GLOB
            )
            # The lesson's claim: the GUI-made script draws gs01's picture.
            reference = gs01_baseline(args.baseline_machine)
            if reference and last:
                gs_vignette.compare_final(
                    ctx,
                    verify,
                    "{0}: final image matches gs01's hand-written script".format(
                        variant
                    ),
                    reference,
                    last,
                )
            elif not reference:
                ctx.notes.append("no gs01 Catalyst baseline to compare with")
            finals[variant] = last
            rows.append(
                gs_vignette.timing_row(run, args.ranks, gs_vignette.files_bytes(images))
            )
            gs_vignette.log_cost(ctx, run)
        if len(finals) == 2:
            gs_vignette.compare_final(
                ctx,
                verify,
                "the checked-in and the freshly exported script draw the same picture",
                finals["catalyst"],
                finals["export"],
            )
        gs_vignette.write_timings(ctx, rows)
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
