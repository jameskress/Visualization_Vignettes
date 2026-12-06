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
# Run by run_local.sh and the site .sbat scripts after each run:
#
#   python3 gs05_validate.py --variant ascent --run-dir output/runs/ascent_np2 --ranks 2
#   python3 gs05_validate.py --variant catalyst --run-dir output/runs/catalyst_np2 \
#       --ranks 2 --other-backend-run output/runs/ascent_np2
#
# Needs h5py to read Ascent's HDF5 files.
#
# Author: James Kress, <james@jameskress.com>

import csv
import glob
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import gs_vignette  # noqa: E402

NAME = "gs05_dataReduction"
IMAGE_GLOB = {"ascent": "gs05_ascent_*.png", "catalyst": "gs05_catalyst_*.png"}
SLICE_Z = 3.15
# The grid's spacing as the backends publish it (Miniapps/gray-scott README).
SPACING = 0.1
# Values on the same point from another rank count or the other library.
# The fields are the same to the last bit on any rank count (the miniapp's
# numerical-equivalence rule); the slice interpolates between the same two
# planes, so only rounding in that interpolation may differ.
VALUE_TOLERANCE = 1e-12


def add_options(group):
    group.add_argument(
        "--other-backend-run",
        default=None,
        help="a run of the other library on the same rank count; the saved "
        "slices must hold the same values",
    )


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
    the set shows whether the copies agree. Also returns every z found.
    """
    points, zs = {}, set()

    def add(x, y, z, u, v):
        key = (int(round(x / SPACING)), int(round(y / SPACING)))
        points.setdefault(key, set()).add((u, v))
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
    return points, zs


def max_difference(a, b, keys):
    worst = 0.0
    for key in keys:
        (ua, va), (ub, vb) = min(a[key]), min(b[key])
        worst = max(worst, abs(ua - ub), abs(va - vb))
    return worst


def final_slice(run_dir, variant):
    steps = saved_steps(run_dir, variant)
    if not steps:
        return None
    return read_slice(steps[max(steps)], variant)[0]


def main(argv=None):
    args = gs_vignette.validator_args(NAME, "gs05 verdict", argv, extend=add_options)
    vignette_common, verify = gs_vignette.import_harness()
    ctx = vignette_common.VignetteContext(
        "{0}_{1}".format(NAME, args.variant), "In situ", args, script_dir=HERE
    )
    try:
        if args.variant == "pvti":
            raise ValueError("gs05 has an ascent and a catalyst variant only")
        run = gs_vignette.judge_run(ctx, args)
        run_dir, expected = run["run_dir"], run["expected"]
        size = run["problem"]["L"]

        steps = saved_steps(run_dir, args.variant)
        ctx.add_metric("slices_saved", len(steps))
        ctx.assert_true(
            "a slice was saved on every output step",
            sorted(steps) == expected,
            "saved on {0}".format(sorted(steps)),
        )

        # What one step cost on disk, against writing u and v everywhere.
        full = size**3 * 2 * 8
        per_step = (
            sum(gs_vignette.files_bytes(f) for f in steps.values()) / len(steps)
            if steps
            else 0
        )
        ctx.notes.append("bytes_written: {0}".format(int(per_step * len(steps))))
        ctx.notes.append("full u and v per step: {0} bytes".format(full))
        if per_step:
            ctx.log(
                "saved {0:.0f} kB per step; u and v on the whole grid would be "
                "{1:.0f} kB ({2:.1f} times more)".format(
                    per_step / 1e3, full / 1e3, full / per_step
                )
            )

        if steps:
            points, zs = read_slice(steps[max(steps)], args.variant)
            owned = {(i, j) for i in range(size) for j in range(size)}
            missing = owned - set(points)
            ctx.add_metric("slice_points", len(owned & set(points)))
            ctx.assert_true(
                "the final slice covers every grid point of the plane",
                not missing,
                "{0} of {1} missing, e.g. {2}".format(
                    len(missing), len(owned), sorted(missing)[:3]
                )
                if missing
                else "{0} points".format(len(owned)),
            )
            clashes = [k for k, v in points.items() if len(v) > 1]
            ctx.assert_true(
                "copies of a point saved by two ranks agree",
                not clashes,
                "{0} points disagree, e.g. {1}".format(len(clashes), clashes[:3]),
            )
            ctx.assert_true(
                "the slice is the plane z = {0}".format(SLICE_Z),
                zs == {SLICE_Z},
                "z values found: {0}".format(sorted(zs)[:5]),
            )
            for label, other_dir, other_variant in (
                ("another rank count", args.reference_run, args.variant),
                ("the other library", args.other_backend_run, None),
            ):
                if not other_dir:
                    continue
                if other_variant is None:
                    other_variant = "catalyst" if args.variant == "ascent" else "ascent"
                other = final_slice(os.path.abspath(other_dir), other_variant)
                if other is None:
                    ctx.assert_true("{0} saved a slice".format(label), False, other_dir)
                    continue
                keys = owned & set(points) & set(other)
                worst = max_difference(points, other, keys)
                detail = (
                    "largest difference {0:.3g} over {1} points (allowed {2:g})".format(
                        worst, len(keys), VALUE_TOLERANCE
                    )
                )
                if keys != owned:
                    detail += "; {0} of the plane's {1} points missing from {2}".format(
                        len(owned - keys), len(owned), other_dir
                    )
                ctx.assert_true(
                    "slice values match {0}".format(label),
                    keys == owned and worst <= VALUE_TOLERANCE,
                    detail,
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
        gs_vignette.log_cost(ctx, run["stats"])
    except Exception as exc:  # the verdict must always be written
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    sys.exit(main())
