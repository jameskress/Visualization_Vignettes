#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs12_hybridReduceThenPostHoc -- the verdict
#
# WHAT YOU WILL LEARN
#
#   - The way between drawing in situ (gs01) and saving the whole grid (gs02):
#     save a surface and a slice in situ, and draw from them afterwards.
#   - That another picture from the saved data costs one short pvbatch run,
#     not a new simulation.
#   - What the saved data can no longer answer, and so what to decide before
#     the run.
#
# WHY IT IS TESTED
#
#   It runs Catalyst's VTPD extractor and pvbatch's reader of those files on
#   each site's stack. It fails when a step's surface or slice is missing, when
#   either holds more or fewer cells than it should or than on another rank
#   count (cells saved twice do not show in a picture), when pvbatch cannot
#   draw from them, when a picture drawn from the saved surface is not the one
#   drawn in situ at that step, or when a final picture differs from another
#   rank count's or from the baseline.
#
# Run by run_local.sh and the site .sbat scripts after the runs of one rank
# count:
#
#   python3 gs12_validate.py --ranks 2 --run catalyst=output/runs/catalyst_np2 \
#       --insitu-run output/runs/insitu_np2 \
#       [--reference-run catalyst=output/runs/catalyst_np1]
#
# Author: James Kress, <james@jameskress.com>

import glob
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import gs_vignette  # noqa: E402

NAME = "gs12_hybridReduceThenPostHoc"
SAVED = ("surface", "slice")
# The pictures drawn from the saved data (gs12_look.py's looks).
LOOKS = ("same", "cutaway")
INSITU = "insitu"  # the second run, which draws in situ
PIECE = re.compile(rb'<Piece\s[^>]*?NumberOfPolys="(\d+)"')
HEADER_BYTES = 65536  # a .vtp's XML comes before its binary data


def saved_files(run_dir, name):
    """The index files of the saved surface or slice, one per step."""
    return gs_vignette.sorted_images(run_dir, "gs12_{0}_*.vtpd".format(name))


def saved_bytes(run_dir, name):
    """Every byte saved for it: the index files and their directories."""
    return sum(
        gs_vignette.tree_bytes(path) if os.path.isdir(path) else os.path.getsize(path)
        for path in glob.glob(
            os.path.join(glob.escape(run_dir), "gs12_{0}_*".format(name))
        )
    )


def cells(index):
    """How many cells (triangles, or squares of the slice) one saved step
    holds, over the files its index names. Raises when a file is missing or
    does not say."""
    with open(index, "r") as handle:
        files = re.findall(r'<DataSet\s[^>]*?file="([^"]+)"', handle.read())
    total = 0
    for name in files:
        path = os.path.join(os.path.dirname(index), name)
        with open(path, "rb") as handle:
            pieces = PIECE.findall(handle.read(HEADER_BYTES))
        if not pieces:
            raise ValueError("{0} does not say how many cells it holds".format(path))
        total += sum(int(count) for count in pieces)
    return total


def cells_by_step(run_dir, name):
    return {
        gs_vignette.step_in_name(path): cells(path)
        for path in saved_files(run_dir, name)
    }


def judge_saved(ctx, args, run):
    """The saved surface and slice: there for every step, with the number of
    cells they should have."""
    reference_dir = args.reference_runs.get("catalyst")
    for name in SAVED:
        gs_vignette.judge_file_steps(
            ctx,
            "catalyst: a saved {0} for each output step".format(name),
            saved_files(run["run_dir"], name),
            run["expected"],
        )
        counts = cells_by_step(run["run_dir"], name)
        last = counts.get(run["expected"][-1]) if run["expected"] else None
        ctx.add_metric("{0}_cells_final".format(name), last)
        ctx.assert_true(
            "catalyst: the final {0} is not empty".format(name),
            bool(last),
            "{0} cells".format(last),
        )
        if name == "slice":
            # One square per grid cell of the plane, on any rank count.
            want = run["problem"]["L"] ** 2
            wrong = {step: n for step, n in counts.items() if n != want}
            ctx.assert_true(
                "catalyst: every slice has one cell per grid cell of the plane",
                bool(counts) and not wrong,
                "expected {0}, got (by step) {1}".format(want, wrong)
                if wrong
                else "{0} cells at each of {1} steps".format(want, len(counts)),
            )
        if reference_dir:
            reference = cells_by_step(reference_dir, name)
            ctx.assert_true(
                "catalyst: the same number of {0} cells as the other rank "
                "count, at every step".format(name),
                bool(counts) and counts == reference,
                "{0} against {1}".format(counts, reference),
            )


def digest(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).digest()


def judge_look(ctx, verify, args, run, look):
    """One pvbatch run on the saved data. Returns (pictures, wall time); the
    time is None when pvbatch failed or ran on another rank count."""
    run_dir = run["run_dir"]
    check = "{0}: pvbatch drew from the saved data and exited cleanly".format(look)
    status = args.look_statuses.get(look)
    if status == gs_vignette.LAUNCH_REFUSED:
        # The record and the pictures that are there are an earlier redraw's.
        why = "the launch was refused; the launcher's output says why"
        ctx.assert_true(check, False, why)
        return [], None
    path = os.path.join(run_dir, "posthoc_{0}_launch.json".format(look))
    launch = gs_vignette.read_json(path) if os.path.isfile(path) else None
    if launch:
        why = "see {0}/posthoc_{1}.log".format(run_dir, look)
    else:
        why = "pvbatch did not run (the simulation failed?), or was stopped"
    if status:
        why = "exit status {0}; {1}".format(status, why)
    # --look-status is optional: without it, the record alone says how it went.
    drawn = ctx.assert_true(
        check, launch is not None and launch["status"] == 0 and not status, why
    )
    pattern = "gs12_{0}_*.png".format(look)
    images, last = gs_vignette.judge_images(
        ctx, look, run_dir, pattern, run["expected"]
    )
    # The pattern grows from step to step, so two equal pictures mean that
    # one step was drawn twice.
    different = {digest(path) for path in images}
    ctx.assert_true(
        "{0}: every step has a picture of its own".format(look),
        len(different) == len(images),
        "{0} different pictures in {1} files".format(len(different), len(images)),
    )
    gs_vignette.judge_final_image(ctx, verify, HERE, args, look, last, pattern)
    if not drawn:
        return images, None
    if launch.get("ranks") != args.ranks:
        ctx.log(
            "{0}: drawn again on {1} rank(s), not on the run's {2}; its time is "
            "left out of the table".format(look, launch.get("ranks"), args.ranks)
        )
        return images, None
    return images, launch["wall_s"]


def judge_against_insitu(ctx, verify, saved, insitu, expected):
    """The headline check: at every step, the picture drawn from the saved
    surface is the one drawn in situ, so saving only the surface lost nothing
    this picture needs."""
    ours, theirs = (
        {gs_vignette.step_in_name(path): path for path in images}
        for images in (saved, insitu)
    )
    differ = []
    for step in expected:
        if step not in ours or step not in theirs:
            differ.append("{0}: no picture to compare".format(step))
            continue
        result = verify.compare_single_image(
            theirs[step], ours[step], verify.DEFAULT_IMAGE_TOLERANCE
        )
        if verify.is_image_failure(result["status"]):
            differ.append("{0}: {1}".format(step, result.get("detail", "")))
    ctx.assert_true(
        "at every step, the picture from the saved surface is the one drawn in situ",
        bool(expected) and not differ,
        "steps that differ: " + "; ".join(differ)
        if differ
        else "{0} steps compared".format(len(expected)),
    )


def seconds(value):
    """A cost-table cell: '-' for a time that is not known."""
    return "{0:.2f}".format(value) if value is not None else "-"


def report(ctx, run, insitu, insitu_bytes, walls):
    """The lesson in numbers: this way beside drawing in situ."""
    steps, side = len(run["expected"]), run["problem"]["L"]
    parts = {name: saved_bytes(run["run_dir"], name) for name in SAVED}
    loops = [r["summary"]["loop_wall_s"] for r in (run, insitu)]
    first = loops[0] + walls["same"] if walls["same"] is not None else None
    rows = [
        (
            "written during the run, MB",
            "{0:.1f}".format(sum(parts.values()) / 1e6),
            "{0:.1f}".format(insitu_bytes / 1e6),
        ),
        (
            "in the simulation's output calls, s",
            *(
                seconds(r["stats"]["vis_total_s"] if r["complete"] else None)
                for r in (run, insitu)
            ),
        ),
        ("start to every picture, s", seconds(first), seconds(loops[1])),
        # In situ the script must be changed and the simulation run again.
        ("then another look, s", seconds(walls["cutaway"]), seconds(loops[1])),
    ]
    ctx.log("")
    ctx.log("{0:<38}{1:>16}{2:>16}".format("", "save, then draw", "draw in situ"))
    for label, hybrid, drawn in rows:
        ctx.log("{0:<38}{1:>16}{2:>16}".format(label, hybrid, drawn))
    ctx.log("")
    # u and v, 8 bytes each, at every grid point.
    full = steps * side**3 * 16
    note = (
        "saved {0:.1f} MB (surface {1:.1f}, slice {2:.1f}); u and v on the whole "
        "grid at the same {3} steps are {4:.1f} MB".format(
            sum(parts.values()) / 1e6,
            parts["surface"] / 1e6,
            parts["slice"] / 1e6,
            steps,
            full / 1e6,
        )
    )
    ctx.log(note)
    ctx.notes.append(note)
    return sum(parts.values())


def options(group):
    group.add_argument(
        "--insitu-run",
        required=True,
        metavar="DIR",
        help="the run of the same simulation that drew in situ (gs12_insitu.py)",
    )
    group.add_argument(
        "--insitu-status", type=int, help="that run's simulation exit status"
    )
    group.add_argument(
        "--look-status",
        action="append",
        default=[],
        metavar="LOOK=STATUS",
        help="the exit status of a look's launch, as run_local.sh saw it",
    )


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs12 verdict", argv, extend=options)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(NAME, "In situ", args, script_dir=HERE)
    try:
        if set(args.runs) != {"catalyst"}:
            raise ValueError(
                "gs12 judges one catalyst run and its --insitu-run; got --run "
                "{0}".format(", ".join(sorted(args.runs)))
            )
        args.look_statuses = {
            look: int(status)
            for look, _, status in (item.partition("=") for item in args.look_status)
        }
        # The shared checks look a run up by its name.
        args.runs[INSITU] = os.path.abspath(args.insitu_run)
        if args.insitu_status is not None:
            args.sim_status[INSITU] = args.insitu_status
        reference = args.reference_runs.get("catalyst")
        if reference:
            args.reference_runs.update((look, reference) for look in LOOKS)

        run = gs_vignette.judge_run(ctx, args, "catalyst")
        judge_saved(ctx, args, run)
        pictures, walls = {}, {}
        for look in LOOKS:
            pictures[look], walls[look] = judge_look(ctx, verify, args, run, look)

        insitu = gs_vignette.judge_run(ctx, args, INSITU)
        images, _ = gs_vignette.judge_images(
            ctx, INSITU, insitu["run_dir"], "gs12_insitu_*.png", insitu["expected"]
        )
        judge_against_insitu(ctx, verify, pictures["same"], images, run["expected"])
        drawn = gs_vignette.files_bytes(images)
        for each in (run, insitu):
            gs_vignette.log_cost(ctx, each)
        saved = report(ctx, run, insitu, drawn, walls)
        gs_vignette.write_timings(
            ctx,
            [
                gs_vignette.timing_row(run, args.ranks, saved),
                gs_vignette.timing_row(insitu, args.ranks, drawn),
            ],
        )
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
