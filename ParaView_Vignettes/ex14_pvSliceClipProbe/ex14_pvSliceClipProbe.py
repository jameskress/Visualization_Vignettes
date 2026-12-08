#
# Visualization Vignettes
#
# ex14_pvSliceClipProbe -- slice, clip and plot over a line, with the line's
#                          values saved to CSV and a chart
#
# WHAT YOU WILL LEARN
#
#   - how to cut a 3D field with a plane (Slice) to see one cross section
#   - how to cut away part of the volume (Clip) to see inside it
#   - how to sample a field along a line (PlotOverLine) and save the samples
#     to a CSV you can open in a spreadsheet or Python
#   - how to draw those samples as a line chart without leaving ParaView
#
# WHY IT IS TESTED
#
#   After the first picture, these are the analyses nearly everyone asks
#   for. PlotOverLine in particular changed its properties and its sampling
#   between ParaView releases (Resolution, SamplingPattern, the arc_length
#   column), and a quiet change in where the samples fall changes every
#   number a user copies into a paper. So the sampled values are kept in a
#   CSV that the harness compares, sample by sample, with a tolerance, and
#   the slice and clip cell counts and value ranges are checked too.
#
# WHAT IT ASSERTS
#
#   The slice is a single plane at z = 0 that spans the grid in x and y; the
#   clip keeps the whole cells on the x <= 0 side, and fewer cells than the
#   grid; the line has the
#   requested number of samples, starts and ends at the requested points and
#   runs the full diagonal length; every sample is valid and inside the
#   field's range. Images of the slice and the clip are compared against the
#   baselines. The chart is written for people, not compared: its axis text
#   is rasterized differently by every renderer.
#
# DATA
#
#   data/noise.silo, mesh "Mesh" (50 x 50 x 50 points over -10..10 on every
#   axis), point scalar "hardyglobal". The same file ex03 reads.
#
# RUNNING IT
#
#   pvbatch --force-offscreen-rendering ex14_pvSliceClipProbe.py
#   pvbatch --force-offscreen-rendering ex14_pvSliceClipProbe.py --samples 400
#
# Author: James Kress, <james@jameskress.com>
#
import csv
import math
import os
import sys


def _bootstrap_common():
    """Put Testing/ on sys.path so vignette_common can be imported."""
    here = None
    try:
        here = os.path.abspath(os.path.dirname(__file__))
    except NameError:  # pragma: no cover
        here = None
    if not here and sys.argv and sys.argv[0]:
        here = os.path.abspath(os.path.dirname(sys.argv[0]))
    if not here:
        here = os.getcwd()
    testing = os.path.abspath(os.path.join(here, "..", "..", "Testing"))
    if testing not in sys.path:
        sys.path.insert(0, testing)
    return here


SCRIPT_DIR = _bootstrap_common()

import vignette_common as vc  # noqa: E402

import paraview  # noqa: E402
from paraview.simple import *  # noqa: E402,F401,F403


VIGNETTE = "ex14_pvSliceClipProbe"
TOOL = "ParaView"

MESH = "Mesh"
FIELD = "hardyglobal"

# The line runs corner to corner through the grid, so it crosses every
# feature of the field and its length (20 * sqrt(3)) is easy to check.
LINE_START = (-10.0, -10.0, -10.0)
LINE_END = (10.0, 10.0, 10.0)

LINE_CSV = "{0}_line.csv".format(VIGNETTE)
SUMMARY_CSV = "{0}_summary.csv".format(VIGNETTE)
SUMMARY_COLUMNS = ("step", "points", "cells", "value_min", "value_max")


def add_arguments(parser):
    parser.add_argument(
        "--samples",
        type=int,
        default=101,
        help="Points sampled along the line (default 101: 100 equal steps).",
    )


def build_view(ctx):
    view = GetActiveViewOrCreate("RenderView")
    view.ViewSize = [ctx.args.image_width, ctx.args.image_height]
    view.ShowAnnotation = False
    view.OrientationAxesVisibility = 0
    view.UseColorPaletteForBackground = 0
    view.BackgroundColorMode = "Single Color"
    view.Background = [0.09, 0.10, 0.12]
    return view


def colour(display, view, value_range, ctx):
    ColorBy(display, ("POINTS", FIELD))
    display.SetScalarBarVisibility(view, False)
    # Rescale after ColorBy: Show and ColorBy rescale the lookup table to the
    # data on their own, which would undo an earlier rescale. One range for
    # every picture, the whole field's, so the colours mean the same thing.
    lut = GetColorTransferFunction(FIELD)
    vc.apply_color_preset(lut, ("Viridis", "Viridis (matplotlib)"), ctx)
    lut.RescaleTransferFunction(float(value_range[0]), float(value_range[1]))


def place_camera(view):
    view.CameraPosition = [0.0, 0.0, 1.0]
    view.CameraFocalPoint = [0.0, 0.0, 0.0]
    view.CameraViewUp = [0.0, 1.0, 0.0]
    ResetCamera(view)
    camera = GetActiveCamera()
    camera.Azimuth(35.0)
    camera.Elevation(25.0)
    ResetCamera(view)


def counts(proxy):
    info = proxy.GetDataInformation()
    return int(info.GetNumberOfPoints()), int(info.GetNumberOfCells())


def field_range(proxy):
    return [float(v) for v in proxy.PointData[FIELD].GetRange(0)]


def save_picture(ctx, view, name, shown):
    place_camera(view)
    path = ctx.image_path("{0}_{1}.png".format(VIGNETTE, name))
    with ctx.phase("render_{0}".format(name)):
        Render(view)
        SaveScreenshot(
            path, view, ImageResolution=[ctx.args.image_width, ctx.args.image_height]
        )
    for proxy in shown:
        Hide(proxy, view)
    width, height = vc.png_size(path)
    ctx.assert_true(
        "{0}: image written at requested resolution".format(name),
        (width, height) == (ctx.args.image_width, ctx.args.image_height),
        "requested {0}x{1}, got {2}x{3}".format(
            ctx.args.image_width, ctx.args.image_height, width, height
        ),
    )


def outline(view, source):
    box = Outline(registrationName="ex14_outline", Input=source)
    display = Show(box, view)
    # An outline carries no arrays, so it draws in its solid colour.
    display.AmbientColor = [0.8, 0.8, 0.8]
    display.DiffuseColor = [0.8, 0.8, 0.8]
    return box


def run(ctx):
    paraview.simple._DisableFirstRenderCameraReset()
    # Silo is read through ParaView's VisIt bridge, an optional build
    # component (PARAVIEW_ENABLE_VISITBRIDGE). A build without it has no
    # VisItSiloReader at all, which is a property of that install rather than
    # a regression, so say so and stop (as ex03 and ex06 do).
    if "VisItSiloReader" not in globals():
        ctx.skip(
            "this ParaView has no VisItSiloReader: it was built without the "
            "VisIt bridge (PARAVIEW_ENABLE_VISITBRIDGE), which this vignette "
            "needs to read Silo"
        )
        return
    path = ctx.dataset("noise_silo")

    with ctx.phase("read"):
        reader = VisItSiloReader(registrationName="noise.silo", FileName=[path])
        reader.MeshStatus = [MESH]
        reader.PointArrayStatus = [FIELD]
        reader.CellArrayStatus = []
        reader.MaterialStatus = []
        UpdatePipeline(proxy=reader)
    # The Silo reader returns a multiblock even for one mesh; merging gives
    # one grid, so the counts below are the grid's.
    grid = MergeBlocks(registrationName="ex14_grid", Input=reader)
    UpdatePipeline(proxy=grid)
    grid_points, grid_cells = counts(grid)
    bounds = [float(b) for b in grid.GetDataInformation().GetBounds()]
    value_range = field_range(grid)
    ctx.log(
        "grid: {0} points, {1} cells, bounds {2}".format(
            grid_points, grid_cells, bounds
        )
    )
    ctx.log("{0} range {1}".format(FIELD, value_range))
    rows = [
        {
            "step": "grid",
            "points": grid_points,
            "cells": grid_cells,
            "value_min": value_range[0],
            "value_max": value_range[1],
        }
    ]

    view = build_view(ctx)

    # -- 1. slice: one plane through the middle ------------------------------
    with ctx.phase("slice"):
        middle = Slice(registrationName="ex14_slice", Input=grid)
        middle.SliceType = "Plane"
        middle.SliceType.Origin = [0.0, 0.0, 0.0]
        middle.SliceType.Normal = [0.0, 0.0, 1.0]
        # By default ParaView splits every cut cell into triangles (4802 on
        # this grid). Off, the slice keeps the grid's own quads (2401), the
        # same count VisIt reports, and is cheaper to draw.
        middle.Triangulatetheslice = 0
        UpdatePipeline(proxy=middle)
    slice_points, slice_cells = counts(middle)
    slice_bounds = [float(b) for b in middle.GetDataInformation().GetBounds()]
    slice_range = field_range(middle)
    ctx.log(
        "slice: {0} points, {1} cells, bounds {2}".format(
            slice_points, slice_cells, slice_bounds
        )
    )
    ctx.assert_true(
        "slice: a flat plane at z = 0",
        abs(slice_bounds[4]) < 1e-6 and abs(slice_bounds[5]) < 1e-6,
        "z bounds {0}".format(slice_bounds[4:6]),
    )
    ctx.assert_true(
        "slice: spans the grid in x and y",
        all(abs(slice_bounds[i] - bounds[i]) < 1e-6 for i in range(4)),
        "slice {0}, grid {1}".format(slice_bounds[:4], bounds[:4]),
    )
    ctx.assert_true(
        "slice: values inside the field's range",
        value_range[0] - 1e-9 <= slice_range[0]
        and slice_range[1] <= value_range[1] + 1e-9,
        "slice {0}, field {1}".format(slice_range, value_range),
    )
    rows.append(
        {
            "step": "slice",
            "points": slice_points,
            "cells": slice_cells,
            "value_min": slice_range[0],
            "value_max": slice_range[1],
        }
    )
    display = Show(middle, view)
    colour(display, view, value_range, ctx)
    box = outline(view, grid)
    save_picture(ctx, view, "slice", [middle, box])

    # -- 2. clip: keep the half with x <= 0 ----------------------------------
    with ctx.phase("clip"):
        half = Clip(registrationName="ex14_clip", Input=grid)
        half.ClipType = "Plane"
        half.ClipType.Origin = [0.0, 0.0, 0.0]
        half.ClipType.Normal = [1.0, 0.0, 0.0]
        # Crinkleclip keeps whole cells instead of cutting them, so the clip
        # is exactly cells of the original grid and its count is exact. Plain
        # Clip would cut the cells the plane passes through into new pieces.
        half.Crinkleclip = 1
        UpdatePipeline(proxy=half)
    clip_points, clip_cells = counts(half)
    clip_bounds = [float(b) for b in half.GetDataInformation().GetBounds()]
    clip_range = field_range(half)
    ctx.log(
        "clip: {0} points, {1} cells, bounds {2}".format(
            clip_points, clip_cells, clip_bounds
        )
    )
    ctx.assert_true(
        "clip: keeps the x <= 0 side",
        abs(clip_bounds[0] - bounds[0]) < 1e-6 and clip_bounds[1] < bounds[1],
        "clip x bounds {0}".format(clip_bounds[:2]),
    )
    ctx.assert_true(
        "clip: fewer cells than the grid, and some",
        0 < clip_cells < grid_cells,
        "clip {0} of {1} cells".format(clip_cells, grid_cells),
    )
    rows.append(
        {
            "step": "clip",
            "points": clip_points,
            "cells": clip_cells,
            "value_min": clip_range[0],
            "value_max": clip_range[1],
        }
    )
    display = Show(half, view)
    colour(display, view, value_range, ctx)
    box = outline(view, grid)
    save_picture(ctx, view, "clip", [half, box])

    # -- 3. plot over a line ---------------------------------------------------
    samples = int(ctx.args.samples)
    with ctx.phase("probe"):
        line = PlotOverLine(registrationName="ex14_line", Input=grid)
        line.Point1 = list(LINE_START)
        line.Point2 = list(LINE_END)
        # Resolution is the number of steps; there is one more sample than
        # steps. "Sample Uniformly" puts them at equal spacing along the line
        # (the other pattern samples where the line crosses cells).
        line.SamplingPattern = "Sample Uniformly"
        line.Resolution = samples - 1
        UpdatePipeline(proxy=line)

    # Fetch the samples to Python. The line is small, so this is cheap;
    # SaveData(LINE_CSV, line) would write the same values with every array.
    data = servermanager.Fetch(line)
    from vtkmodules.numpy_interface import dataset_adapter as dsa

    wrapped = dsa.WrapDataObject(data)
    values = [float(v) for v in wrapped.PointData[FIELD]]
    arc = [float(v) for v in wrapped.PointData["arc_length"]]
    valid = [int(v) for v in wrapped.PointData["vtkValidPointMask"]]
    points = [tuple(float(c) for c in p) for p in wrapped.Points]

    line_path = ctx.add_numeric_extract(LINE_CSV, key_columns=["sample"])
    with open(line_path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sample", "arc_length", "x", "y", "z", FIELD])
        for i, (s, p, v) in enumerate(zip(arc, points, values)):
            writer.writerow([i, s, p[0], p[1], p[2], v])

    length = math.sqrt(sum((b - a) ** 2 for a, b in zip(LINE_START, LINE_END)))
    ctx.log("line: {0} samples over length {1:.4f}".format(len(values), length))
    ctx.assert_true(
        "line: the requested number of samples",
        len(values) == samples,
        "got {0}, asked for {1}".format(len(values), samples),
    )
    ctx.assert_close("line: starts at the start point", arc[0], 0.0, 1e-9)
    # arc_length is float32, so it agrees with the exact length to about
    # seven digits, not to an absolute 1e-6.
    ctx.assert_close("line: runs the full diagonal", arc[-1], length, 1e-6 * length)
    ctx.assert_true(
        "line: first and last samples at the end points",
        all(abs(a - b) < 1e-6 for a, b in zip(points[0], LINE_START))
        and all(abs(a - b) < 1e-6 for a, b in zip(points[-1], LINE_END)),
        "first {0}, last {1}".format(points[0], points[-1]),
    )
    ctx.assert_true(
        "line: every sample landed inside the grid",
        all(valid),
        "{0} of {1} samples invalid".format(valid.count(0), len(valid)),
    )
    ctx.assert_true(
        "line: samples inside the field's range",
        value_range[0] - 1e-9 <= min(values) and max(values) <= value_range[1] + 1e-9,
        "line [{0}, {1}], field {2}".format(min(values), max(values), value_range),
    )
    rows.append(
        {
            "step": "line",
            "points": len(values),
            "cells": 0,
            "value_min": min(values),
            "value_max": max(values),
        }
    )

    # -- the chart, for people ---------------------------------------------------
    chart_dir = os.path.join(ctx.output_dir, "charts")
    if not os.path.isdir(chart_dir):
        os.makedirs(chart_dir)
    chart = CreateView("XYChartView")
    chart.ViewSize = [ctx.args.image_width, ctx.args.image_height // 2]
    chart.LeftAxisTitle = FIELD
    chart.BottomAxisTitle = "distance along the line"
    chart.ShowLegend = 0
    plotted = Show(line, chart)
    plotted.UseIndexForXAxis = 0
    plotted.XArrayName = "arc_length"
    plotted.SeriesVisibility = [FIELD]
    Render(chart)
    SaveScreenshot(
        os.path.join(chart_dir, "{0}_line_chart.png".format(VIGNETTE)), chart
    )
    ctx.log("wrote the line chart to {0}".format(chart_dir))

    summary = ctx.add_numeric_extract(SUMMARY_CSV, key_columns=["step"])
    with open(summary, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    ctx.add_metric("slice_cells", slice_cells)
    ctx.add_metric("clip_cells", clip_cells)
    ctx.add_metric("line_samples", len(values))


def main():
    args = vc.parse_args(
        VIGNETTE,
        TOOL,
        description="Slice, clip and plot over a line, and save the line's "
        "values to CSV and a chart.",
        extend=add_arguments,
    )
    ctx = vc.VignetteContext(VIGNETTE, TOOL, args, script_dir=SCRIPT_DIR)
    try:
        run(ctx)
    except Exception as exc:  # noqa: BLE001 - a vignette must report, not raise
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    vc.exit_vignette(main())
