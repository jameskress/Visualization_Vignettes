#
# Visualization Vignettes
#
# ex14_visitSliceClipProbe -- slice, clip and plot over a line (Lineout),
#                             with the line's values saved to CSV and a chart
#
# WHAT YOU WILL LEARN
#
#   - how to cut a 3D field with a plane (the Slice operator) to see one
#     cross section
#   - how to cut away part of the volume (the Clip operator) to see inside it
#   - how to sample a field along a line (Lineout) and save the samples to a
#     CSV you can open in a spreadsheet or Python
#   - how to save the Lineout's curve window as a chart
#
# WHY IT IS TESTED
#
#   After the first picture, these are the analyses nearly everyone asks
#   for. Where Lineout puts its samples is a detail users rarely check and
#   that changes every number they copy into a paper: VisIt 3.5.0 spaces N
#   samples a length/N apart, so the last one falls one step short of the end
#   point (ParaView's PlotOverLine includes both ends). So the samples are
#   kept in a CSV that the harness compares, sample by sample, with a
#   tolerance, the spacing is asserted, and the slice and clip zone counts
#   and value ranges are checked too.
#
# WHAT IT ASSERTS
#
#   The slice is a single plane at z = 0 that spans the grid in x and y; the
#   clip keeps the whole zones on the x <= 0 side, and fewer zones than the
#   grid; the Lineout has the requested number of samples, starts at the
#   start point, is evenly spaced at length/N, and every value is inside the
#   field's range. Images of the slice and the clip are compared against the
#   baselines. The chart is written for people, not compared: its axis text
#   is rasterized differently by every renderer.
#
# DATA
#
#   data/noise.silo, mesh "Mesh" (50 x 50 x 50 nodes over -10..10 on every
#   axis), nodal scalar "hardyglobal". The same file ex03 reads.
#
# RUNNING IT
#
#   visit -noconfig -cli -nowin -s ex14_visitSliceClipProbe.py
#   visit -noconfig -cli -nowin -s ex14_visitSliceClipProbe.py --samples 400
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
    except NameError:  # pragma: no cover - VisIt CLI without __file__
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


VIGNETTE = "ex14_visitSliceClipProbe"
TOOL = "VisIt"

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
        help="Points sampled along the line (default 101).",
    )


def query_value(name, **kwargs):
    """Run a VisIt query and return its output, failing by name if empty."""
    Query(name, **kwargs)
    value = GetQueryOutputValue()
    if value is None:
        raise vc.VignetteError(
            "VisIt query {0!r} returned no value; the plot is usually in an "
            "error state, see the log above.".format(name)
        )
    return value


def measure():
    """Node and zone counts, extents and range of what is drawn now."""
    nodes = int(query_value("NumNodes", use_actual_data=1))
    zones = int(query_value("NumZones", use_actual_data=1))
    extents = [float(v) for v in query_value("SpatialExtents", use_actual_data=1)]
    minmax = query_value("MinMax", use_actual_data=1)
    return nodes, zones, extents, [float(minmax[0]), float(minmax[1])]


def configure_annotations():
    annotation = AnnotationAttributes()
    annotation.userInfoFlag = 0
    annotation.databaseInfoFlag = 0
    annotation.legendInfoFlag = 0
    annotation.axes3D.visible = 0
    annotation.axes3D.triadFlag = 0
    # The grid's box, as context for the slice and the clip.
    annotation.axes3D.bboxFlag = 1
    annotation.backgroundMode = annotation.Solid
    annotation.backgroundColor = (23, 26, 31, 255)
    annotation.foregroundColor = (204, 204, 204, 255)
    SetAnnotationAttributes(annotation)


def save_attributes(ctx, directory, filename, height=None):
    save_atts = SaveWindowAttributes()
    save_atts.family = 0
    save_atts.format = save_atts.PNG
    save_atts.width = ctx.args.image_width
    save_atts.height = height or ctx.args.image_height
    save_atts.resConstraint = save_atts.NoConstraint
    save_atts.outputToCurrentDirectory = 0
    save_atts.outputDirectory = directory
    save_atts.fileName = filename
    return save_atts


def pseudocolor(ctx, value_range):
    atts = PseudocolorAttributes()
    atts.colorTableName = vc.ensure_color_table(
        ctx,
        "viridis",
        ColorTableNames,
        AddColorTable,
        ColorControlPointList,
        ColorControlPoint,
    )
    atts.legendFlag = 0
    # One range for every picture, the whole field's, so the colours mean
    # the same thing in each.
    atts.minFlag, atts.min = 1, float(value_range[0])
    atts.maxFlag, atts.max = 1, float(value_range[1])
    SetPlotOptions(atts)


def tidy_chart():
    """Plain axis titles and no extras in the Lineout's curve window.

    By default the curve window shows the user name, the date, the database
    and a legend, labels the curve "A", and titles the axes with the units
    the Silo file declares (Joules, parsec), which are made up for this test
    file.
    """
    curve = CurveAttributes()
    curve.showLabels = 0
    curve.showLegend = 0
    SetPlotOptions(curve)
    annotation = AnnotationAttributes()
    annotation.userInfoFlag = 0
    annotation.databaseInfoFlag = 0
    annotation.legendInfoFlag = 0
    for axis, title in (
        (annotation.axes2D.xAxis, "distance along the line"),
        (annotation.axes2D.yAxis, FIELD),
    ):
        axis.title.userTitle = 1
        axis.title.title = title
        axis.title.userUnits = 1
        axis.title.units = ""
    SetAnnotationAttributes(annotation)


def place_camera():
    # The same direction as ParaView's camera.Azimuth(35), Elevation(25).
    normal = (0.5198, 0.4226, 0.7424)
    up = (-0.2424, 0.9063, -0.3462)
    view = GetView3D()
    view.viewNormal = normal
    view.viewUp = up
    SetView3D(view)
    ResetView()
    view = GetView3D()
    view.viewNormal = normal
    view.viewUp = up
    SetView3D(view)


def save_picture(ctx, name):
    place_camera()
    image_name = "{0}_{1}.png".format(VIGNETTE, name)
    SetSaveWindowAttributes(save_attributes(ctx, ctx.output_dir, image_name))
    with ctx.phase("render_{0}".format(name)):
        SaveWindow()
    ctx.image_path(image_name)
    width, height = vc.png_size(os.path.join(ctx.output_dir, image_name))
    ctx.assert_true(
        "{0}: image written at requested resolution".format(name),
        (width, height) == (ctx.args.image_width, ctx.args.image_height),
        "requested {0}x{1}, got {2}x{3}".format(
            ctx.args.image_width, ctx.args.image_height, width, height
        ),
    )


def run(ctx):
    engine_launched = vc.open_visit_engine(ctx, OpenComputeEngine)
    ctx.notes.append("compute_engine_launched={0}".format(bool(engine_launched)))
    path = ctx.dataset("noise_silo")

    with ctx.phase("read"):
        if not OpenDatabase(path, 0):
            raise vc.VignetteError("OpenDatabase failed for {0}".format(path))
        AddPlot("Pseudocolor", FIELD, 1, 0)
        configure_annotations()
        DrawPlots()
    grid_nodes, grid_zones, bounds, value_range = measure()
    pseudocolor(ctx, value_range)
    ctx.log(
        "grid: {0} nodes, {1} zones, extents {2}".format(grid_nodes, grid_zones, bounds)
    )
    ctx.log("{0} range {1}".format(FIELD, value_range))
    rows = [
        {
            "step": "grid",
            "points": grid_nodes,
            "cells": grid_zones,
            "value_min": value_range[0],
            "value_max": value_range[1],
        }
    ]

    # -- 1. slice: one plane through the middle ------------------------------
    AddOperator("Slice")
    cut = SliceAttributes()
    cut.originType = cut.Point
    cut.originPoint = (0.0, 0.0, 0.0)
    cut.axisType = cut.ZAxis
    # project2d = 0 keeps the slice where it is in 3D; 1 lays it flat in 2D.
    cut.project2d = 0
    SetOperatorOptions(cut)
    with ctx.phase("slice"):
        DrawPlots()
    slice_nodes, slice_zones, slice_bounds, slice_range = measure()
    ctx.log(
        "slice: {0} nodes, {1} zones, extents {2}".format(
            slice_nodes, slice_zones, slice_bounds
        )
    )
    ctx.assert_true(
        "slice: a flat plane at z = 0",
        abs(slice_bounds[4]) < 1e-6 and abs(slice_bounds[5]) < 1e-6,
        "z extents {0}".format(slice_bounds[4:6]),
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
            "points": slice_nodes,
            "cells": slice_zones,
            "value_min": slice_range[0],
            "value_max": slice_range[1],
        }
    )
    save_picture(ctx, "slice")
    RemoveLastOperator()

    # -- 2. clip: keep the half with x <= 0 ----------------------------------
    AddOperator("Clip")
    clip = ClipAttributes()
    clip.funcType = clip.Plane
    clip.plane1Status, clip.plane2Status, clip.plane3Status = 1, 0, 0
    clip.plane1Origin = (0.0, 0.0, 0.0)
    clip.plane1Normal = (1.0, 0.0, 0.0)
    clip.planeInverse = 0
    # crinkleClip keeps whole zones instead of cutting them, so the clip is
    # exactly zones of the original grid and its count is exact.
    clip.crinkleClip = 1
    SetOperatorOptions(clip)
    with ctx.phase("clip"):
        DrawPlots()
    clip_nodes, clip_zones, clip_bounds, clip_range = measure()
    ctx.log(
        "clip: {0} nodes, {1} zones, extents {2}".format(
            clip_nodes, clip_zones, clip_bounds
        )
    )
    ctx.assert_true(
        "clip: keeps the x <= 0 side",
        abs(clip_bounds[0] - bounds[0]) < 1e-6 and clip_bounds[1] < bounds[1],
        "clip x extents {0}".format(clip_bounds[:2]),
    )
    ctx.assert_true(
        "clip: fewer zones than the grid, and some",
        0 < clip_zones < grid_zones,
        "clip {0} of {1} zones".format(clip_zones, grid_zones),
    )
    rows.append(
        {
            "step": "clip",
            "points": clip_nodes,
            "cells": clip_zones,
            "value_min": clip_range[0],
            "value_max": clip_range[1],
        }
    )
    save_picture(ctx, "clip")
    RemoveLastOperator()

    # -- 3. Lineout ------------------------------------------------------------
    samples = int(ctx.args.samples)
    lineout = GetGlobalLineoutAttributes()
    # samplingOn = 1 samples at evenly spaced points; 0 samples where the line
    # crosses zone boundaries, so the count depends on the mesh.
    lineout.samplingOn = 1
    lineout.numSamples = samples
    lineout.createWindow = 1
    lineout.windowId = 2
    SetGlobalLineoutAttributes(lineout)
    with ctx.phase("probe"):
        Lineout(start_point=LINE_START, end_point=LINE_END, num_samples=samples)
    SetActiveWindow(2)
    curve = GetPlotInformation().get("Curve")
    if not curve:
        raise vc.VignetteError("Lineout made no curve in window 2")
    # The curve is flat: (distance0, value0, distance1, value1, ...).
    arc = [float(v) for v in curve[0::2]]
    values = [float(v) for v in curve[1::2]]

    line_path = ctx.add_numeric_extract(LINE_CSV, key_columns=["sample"])
    with open(line_path, "w") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["sample", "arc_length", FIELD])
        for i, (s, v) in enumerate(zip(arc, values)):
            writer.writerow([i, s, v])

    length = math.sqrt(sum((b - a) ** 2 for a, b in zip(LINE_START, LINE_END)))
    step = length / samples
    ctx.log("line: {0} samples over length {1:.4f}".format(len(values), length))
    ctx.assert_true(
        "line: the requested number of samples",
        len(values) == samples,
        "got {0}, asked for {1}".format(len(values), samples),
    )
    ctx.assert_close("line: starts at the start point", arc[0], 0.0, 1e-9)
    # Distances are float32: compare to about seven digits of the length.
    ctx.assert_true(
        "line: samples evenly spaced length/N apart",
        all(abs(arc[i] - i * step) <= 1e-6 * length for i in range(len(arc))),
        "step {0}, last sample at {1} of {2}".format(step, arc[-1], length),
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

    # -- the chart, for people -------------------------------------------------
    chart_dir = os.path.join(ctx.output_dir, "charts")
    if not os.path.isdir(chart_dir):
        os.makedirs(chart_dir)
    tidy_chart()
    chart_name = "{0}_line_chart.png".format(VIGNETTE)
    SetSaveWindowAttributes(
        save_attributes(ctx, chart_dir, chart_name, height=ctx.args.image_height // 2)
    )
    SaveWindow()
    ctx.log("wrote the line chart to {0}".format(chart_dir))
    DeleteAllPlots()
    SetActiveWindow(1)
    DeleteAllPlots()
    CloseDatabase(path)

    summary = ctx.add_numeric_extract(SUMMARY_CSV, key_columns=["step"])
    with open(summary, "w") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    ctx.add_metric("slice_cells", slice_zones)
    ctx.add_metric("clip_cells", clip_zones)
    ctx.add_metric("line_samples", len(values))


def main():
    args = vc.parse_args(
        VIGNETTE,
        TOOL,
        description="Slice, clip and Lineout, and save the line's values to "
        "CSV and a chart.",
        extend=add_arguments,
    )
    ctx = vc.VignetteContext(VIGNETTE, TOOL, args, script_dir=SCRIPT_DIR)
    try:
        run(ctx)
        code = ctx.finish()
    except Exception as exc:  # noqa: BLE001 - a vignette must report, not raise
        code = ctx.abort(exc)

    vc.finish_visit_session(
        ctx, code, close_compute_engine=CloseComputeEngine, exit_func=exit
    )


if __name__ == "__main__":
    main()
