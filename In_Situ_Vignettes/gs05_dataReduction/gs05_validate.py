#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs05_dataReduction -- the verdict
#
# WHAT YOU WILL LEARN
#
#   - How to save less: instead of u and v on the whole grid every 100
#     steps, the simulation saves one slice through it, in situ. Ascent
#     writes it as a Conduit Blueprint mesh in HDF5; Catalyst writes a CSV
#     table of points.
#   - How much that saves, and why it is less than you might guess: a slice
#     of a 64^3 grid holds 1/64 of the points, but its coordinates and cells
#     are written explicitly, so the files are about a tenth of a full write.
#     The saving grows with the grid (a slice is L^2 points, the grid L^3).
#   - How to check reduced data: read it back and make sure it covers the
#     whole plane, once, with the same values on any rank count.
#
# WHY IT IS TESTED
#
#   It runs Ascent's relay extract and Catalyst's CSV extractor on each
#   site's stack. It fails when a step's saved slice is missing, when the
#   slice read back misses a grid point or holds two different values for
#   one point (a decomposition or ghost bug), when its values differ from
#   another rank count's or from the other library's, or when the picture of
#   the slice differs from the baseline.
#
# Run by run_local.sh and the site .sbat scripts after both libraries'
# runs of one rank count, judging them together:
#
#   python3 gs05_validate.py --ranks 2 \
#       --run ascent=output/runs/ascent_np2 --run catalyst=output/runs/catalyst_np2 \
#       [--reference-run ascent=output/runs/ascent_np1 ...]
#
# One results JSON (gs05_dataReduction_results.json), checks and metrics
# prefixed by library, final pictures as gs05_dataReduction_<library>.png,
# costs in gs05_dataReduction_insitu_timing.csv.
#
# Needs h5py to read Ascent's HDF5 files.
#
# Author: James Kress, <james@jameskress.com>

import csv
import glob
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import gs_vignette  # noqa: E402

NAME = "gs05_dataReduction"
IMAGE_GLOB = {"ascent": "gs05_ascent_*.png", "catalyst": "gs05_catalyst_*.png"}
SLICE_Z = 3.15
# The grid's spacing as the backends publish it (Miniapps/gray-scott README).
SPACING = 0.1
# Values on the same point from another rank count, the other library, or
# another rank's copy. The fields are the same to the last bit on any rank
# count (the miniapp's numerical-equivalence rule), so only where the slice
# is placed between the same two planes may differ:
# - Catalyst places it in double precision: only rounding differs.
# - Ascent places it in single precision relative to each block's origin.
#   Blocks that start at different z put it at different heights (3.15000005
#   and 3.15000014 at 8 ranks, z split at 3.2), so u and v differ by the
#   fields' change over about 1e-7 in z: up to 6.8e-10, between two ranks'
#   copies and from one rank, measured on KW61316 and Ibex (8 Dec 2026).
#   1e-7 leaves room for steeper fields; a wrong plane or wrong data
#   differs by far more.
VALUE_TOLERANCE = {"catalyst": 1e-12, "ascent": 1e-7}
# How far a saved point may sit from its grid point: x and y are on the
# grid to the precision they are stored in (single precision at worst,
# about 4e-7 at x = 6.3), and a point a fraction of a cell off is wrong.
COORD_TOLERANCE = 1e-5


# The step number in each saved file's name: Ascent's relay extract names
# the cycle ("gs05_slice.cycle_000900.root"), the Catalyst script the
# timestep ("gs05_slice_000900.csv").
STEP_RE = {
    "ascent": re.compile(r"^gs05_slice\.cycle_(\d+)\.root$"),
    "catalyst": re.compile(r"^gs05_slice_(\d+)\.csv$"),
}


def saved_steps(run_dir, variant):
    """{step: [files]} of the saved slice, per output step."""
    steps = {}
    for name in os.listdir(run_dir):
        match = STEP_RE[variant].match(name)
        if not match:
            continue
        path = os.path.join(run_dir, name)
        files = [path]
        if variant == "ascent":
            # With more than one rank, the domains are in a directory named
            # like the .root file without its extension.
            files += sorted(glob.glob(os.path.join(path[: -len(".root")], "*.hdf5")))
        steps[int(match.group(1))] = files
    return steps


def read_slice(files, variant):
    """{(i, j): set of (u, v)} for the slice's points, keyed by grid index.

    Points on a rank boundary are saved once per rank that holds them (each
    rank's block includes its halo), so a point may appear more than once;
    the set shows whether the copies agree. Also returns every z found, and
    {"off_grid": [(x, y)], "nonfinite": [(x, y)]}: points not on a grid
    point, which rounding to an index would hide, and points whose u or v is
    NaN or infinite, which no comparison of differences would catch.
    """
    points, zs = {}, set()
    problems = {"off_grid": [], "nonfinite": []}

    def add(x, y, z, u, v):
        i, j = int(round(x / SPACING)), int(round(y / SPACING))
        if max(abs(x - i * SPACING), abs(y - j * SPACING)) > COORD_TOLERANCE:
            problems["off_grid"].append((x, y))
            return
        if not (math.isfinite(u) and math.isfinite(v)):
            problems["nonfinite"].append((x, y))
            return
        points.setdefault((i, j), set()).add((u, v))
        # Six decimals: Ascent places the slice plane in single precision
        # (3.150000047), Catalyst in double.
        zs.add(round(z, 6))

    if variant == "ascent":
        import h5py

        def meshes(group):
            # A Blueprint mesh is a group with coordinate values and fields.
            # With several ranks each domain file holds one at its top; with
            # one rank Ascent writes it into the .root file itself. The root
            # file's blueprint_index has the same names without the values.
            if "coordsets/coords/values" in group and "fields" in group:
                yield group
                return
            for item in group.values():
                if isinstance(item, h5py.Group):
                    for found in meshes(item):
                        yield found

        for path in files:
            with h5py.File(path, "r") as handle:
                for mesh in meshes(handle):
                    values = mesh["coordsets/coords/values"]
                    for x, y, z, u, v in zip(
                        values["x"][:],
                        values["y"][:],
                        values["z"][:],
                        mesh["fields/u/values"][:],
                        mesh["fields/v/values"][:],
                    ):
                        add(float(x), float(y), float(z), float(u), float(v))
    else:
        with open(files[0], newline="") as handle:
            for row in csv.DictReader(handle):
                add(
                    float(row["xyz:0"]),
                    float(row["xyz:1"]),
                    float(row["xyz:2"]),
                    float(row["u"]),
                    float(row["v"]),
                )
    return points, zs, problems


def max_difference(a, b, keys):
    worst = 0.0
    for key in keys:
        (ua, va), (ub, vb) = min(a[key]), min(b[key])
        diff = max(abs(ua - ub), abs(va - vb))
        # max() would skip a NaN; read_slice keeps them out, and this makes
        # sure a comparison never passes one.
        worst = max(worst, diff if math.isfinite(diff) else math.inf)
    return worst


def final_slice(run_dir, variant):
    steps = saved_steps(run_dir, variant)
    if not steps:
        return None
    return read_slice(steps[max(steps)], variant)[0]


def copy_spread(copies):
    """How far apart the copies of one point are, in u or v."""
    return max(max(c[i] for c in copies) - min(c[i] for c in copies) for i in (0, 1))


def compare_slices(ctx, label, points, other, owned, where, tolerance):
    """Assert two final slices hold the same values on every grid point."""
    keys = owned & set(points) & set(other)
    worst = max_difference(points, other, keys)
    detail = "largest difference {0:.3g} over {1} points (allowed {2:g})".format(
        worst, len(keys), tolerance
    )
    if keys != owned:
        detail += "; {0} of the plane's {1} points missing from {2}".format(
            len(owned - keys), len(owned), where
        )
    return ctx.assert_true(label, keys == owned and worst <= tolerance, detail)


def judge_variant(ctx, verify, args, variant):
    """Every check of one library's run. Returns (timing row, final slice)."""
    run = gs_vignette.judge_run(ctx, args, variant)
    run_dir, expected = run["run_dir"], run["expected"]
    size = run["problem"]["L"]

    steps = saved_steps(run_dir, variant)
    ctx.add_metric("{0}_slices_saved".format(variant), len(steps))
    ctx.assert_true(
        "{0}: a slice was saved on every output step".format(variant),
        sorted(steps) == expected,
        "saved on {0}".format(sorted(steps)),
    )

    # What one step cost on disk, against writing u and v everywhere.
    full = size**3 * 2 * 8
    saved = sum(gs_vignette.files_bytes(f) for f in steps.values())
    if steps:
        per_step = saved / len(steps)
        ctx.log(
            "{0}: saved {1:.0f} kB per step; u and v on the whole grid would be "
            "{2:.0f} kB ({3:.1f} times more)".format(
                variant, per_step / 1e3, full / 1e3, full / per_step
            )
        )

    points = None
    owned = {(i, j) for i in range(size) for j in range(size)}
    if steps:
        points, zs, problems = read_slice(steps[max(steps)], variant)
        ctx.assert_true(
            "{0}: every saved point is on the grid".format(variant),
            not problems["off_grid"],
            "{0} off the grid, e.g. {1}".format(
                len(problems["off_grid"]), problems["off_grid"][:3]
            )
            if problems["off_grid"]
            else "",
        )
        ctx.assert_true(
            "{0}: every saved u and v is finite".format(variant),
            not problems["nonfinite"],
            "{0} points with NaN or infinity, e.g. {1}".format(
                len(problems["nonfinite"]), problems["nonfinite"][:3]
            )
            if problems["nonfinite"]
            else "",
        )
        missing = owned - set(points)
        ctx.add_metric("{0}_slice_points".format(variant), len(owned & set(points)))
        ctx.assert_true(
            "{0}: the final slice covers every grid point of the plane".format(variant),
            not missing,
            "{0} of {1} missing, e.g. {2}".format(
                len(missing), len(owned), sorted(missing)[:3]
            )
            if missing
            else "{0} points".format(len(owned)),
        )
        tolerance = VALUE_TOLERANCE[variant]
        spreads = {k: copy_spread(v) for k, v in points.items() if len(v) > 1}
        clashes = sorted(k for k, spread in spreads.items() if spread > tolerance)
        ctx.assert_true(
            "{0}: copies of a point saved by two ranks agree".format(variant),
            not clashes,
            "{0} points disagree by more than {1:g}, e.g. {2}".format(
                len(clashes), tolerance, clashes[:3]
            )
            if clashes
            else "{0} points with copies, largest spread {1:.3g}".format(
                len(spreads), max(spreads.values(), default=0.0)
            ),
        )
        ctx.assert_true(
            "{0}: the slice is the plane z = {1}".format(variant, SLICE_Z),
            zs == {SLICE_Z},
            "z values found: {0}".format(sorted(zs)[:5]),
        )
        # A validated field quantity, deterministic for these settings: the
        # range of v on the final slice, rounded well above the 1e-12 the
        # rank counts and libraries agree to.
        v_values = [v for copies in points.values() for _, v in copies]
        # With no valid point there is no range; the coverage check has
        # already failed, and the other library is still judged.
        if v_values:
            ctx.add_metric("{0}_slice_v_min".format(variant), round(min(v_values), 6))
            ctx.add_metric("{0}_slice_v_max".format(variant), round(max(v_values), 6))
        reference_dir = args.reference_runs.get(variant)
        if reference_dir:
            other = final_slice(reference_dir, variant)
            if other is None:
                ctx.assert_true(
                    "{0}: the other rank count saved a slice".format(variant),
                    False,
                    reference_dir,
                )
            else:
                compare_slices(
                    ctx,
                    "{0}: slice values match the other rank count".format(variant),
                    points,
                    other,
                    owned,
                    reference_dir,
                    tolerance,
                )

    images, last = gs_vignette.judge_images(
        ctx, variant, run_dir, IMAGE_GLOB[variant], expected
    )
    gs_vignette.judge_final_image(
        ctx, verify, HERE, args, variant, last, IMAGE_GLOB[variant]
    )
    gs_vignette.log_cost(ctx, run)
    # bytes_written is everything the run wrote for the reader, as in gs01:
    # the saved slices and the pictures. The slices alone are in the log
    # line above, against a full write.
    written = saved + gs_vignette.files_bytes(images)
    return gs_vignette.timing_row(run, args.ranks, written), points, owned


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs05 verdict", argv)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(NAME, "In situ", args, script_dir=HERE)
    try:
        rows, slices = [], {}
        for variant in sorted(args.runs):
            if variant not in IMAGE_GLOB:
                raise ValueError("gs05 has an ascent and a catalyst variant only")
            row, points, owned = judge_variant(ctx, verify, args, variant)
            rows.append(row)
            slices[variant] = points
        if "ascent" in slices and "catalyst" in slices:
            # Two libraries, two file formats, one simulation: the saved
            # values must be the same. A library that saved nothing has
            # already failed; say the comparison could not be made.
            if slices["ascent"] is None or slices["catalyst"] is None:
                ctx.log("Ascent and Catalyst slices not compared: one saved none")
            else:
                compare_slices(
                    ctx,
                    "Ascent and Catalyst saved the same slice",
                    slices["catalyst"],
                    slices["ascent"],
                    owned,
                    args.runs["ascent"],
                    VALUE_TOLERANCE["ascent"],
                )
        gs_vignette.write_timings(ctx, rows)
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
