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
#     without it; in situ on several ranks the surface is shaded wrongly
#     along the rank boundaries.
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
#   where a missing Ghost Cells filter shows as seams in the shading.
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
        ctx.log(
            "export took {0:.1f} s with {1}".format(
                launch.get("wall_s") or 0.0, launch.get("pvbatch")
            )
        )
        detail = ""
    elif launch.get("error"):
        detail = launch["error"]
    else:
        detail = "exit status {0} of {1}, script {2}; see {3}".format(
            launch.get("status"),
            launch.get("pvbatch"),
            script if os.path.isfile(script) else "not written",
            os.path.join(run_dir, "export.log"),
        )
    return ctx.assert_true(name, ok, detail)


def judge_script_used(ctx, run_dir):
    """The export run must have run the script it exported. Were it handed
    the checked-in one, or another run's, every picture check would still
    pass, and this export would go untested."""
    settings = gs_vignette.read_json(os.path.join(run_dir, "settings.json"))
    launch = gs_vignette.read_json(os.path.join(run_dir, gs_vignette.EXPORT_RECORD))
    # Both paths are as they were at the run: the directory may have moved
    # since. The simulation ran there, so a relative path starts there.
    exported = launch["script"]
    used = settings.get("catalyst_script_path") or ""
    ok = bool(used) and os.path.realpath(
        os.path.join(os.path.dirname(exported), used)
    ) == os.path.realpath(exported)
    return ctx.assert_true(
        "export: the simulation ran the script it exported",
        ok,
        ""
        if ok
        else "catalyst_script_path is {0}, not {1}".format(used or "not set", exported),
    )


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


def judge_variant(ctx, verify, args, variant):
    """Judge one variant's run. Returns (final picture, timing row), or None
    when the export wrote no script, so there is no simulation to judge."""
    run_dir = args.runs[variant]
    # After a refused launch the directory may hold an earlier run's export:
    # judge_run() says so and stops.
    refused = args.sim_status.get(variant) == gs_vignette.LAUNCH_REFUSED
    if variant == "export" and not refused:
        if not judge_export(ctx, run_dir):
            return None
        judge_script_used(ctx, run_dir)
        note_script_difference(
            ctx, os.path.join(run_dir, "gs03_catalyst.py"), CHECKED_IN_SCRIPT
        )
    run = gs_vignette.judge_run(ctx, args, variant)
    images, last = gs_vignette.judge_images(
        ctx, variant, run["run_dir"], IMAGE_GLOB, run["expected"]
    )
    gs_vignette.judge_final_image(ctx, verify, HERE, args, variant, last, IMAGE_GLOB)
    # The lesson's claim: the GUI-made script draws gs01's picture.
    reference = gs01_baseline(args.baseline_machine)
    if reference and last:
        gs_vignette.compare_final(
            ctx,
            verify,
            "{0}: final image matches gs01's hand-written script".format(variant),
            reference,
            last,
        )
    elif not reference:
        ctx.notes.append("no gs01 Catalyst baseline to compare with")
    gs_vignette.log_cost(ctx, run)
    return last, gs_vignette.timing_row(
        run, args.ranks, gs_vignette.files_bytes(images)
    )


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs03 verdict", argv)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(NAME, "In situ", args, script_dir=HERE)
    try:
        unknown = set(args.runs) - set(VARIANTS)
        if unknown:
            raise ValueError("gs03 has a catalyst and an export variant only")
        rows, finals = [], {}
        for variant in sorted(args.runs):
            # One variant that cannot be judged (no performance record, say)
            # fails on its own; the other is still judged and named.
            try:
                judged = judge_variant(ctx, verify, args, variant)
            except Exception as exc:
                ctx.assert_true(
                    "{0}: judged".format(variant),
                    False,
                    "{0}: {1}".format(type(exc).__name__, exc),
                )
                continue
            if judged:
                finals[variant], row = judged
                rows.append(row)
        if len(finals) == 2:
            gs_vignette.compare_final(
                ctx,
                verify,
                "the catalyst and the export run draw the same picture",
                finals["catalyst"],
                finals["export"],
            )
        gs_vignette.write_timings(ctx, rows)
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
