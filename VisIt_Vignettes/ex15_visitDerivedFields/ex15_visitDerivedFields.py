#
# Visualization Vignettes
#
# ex15_visitDerivedFields -- derived quantities: expressions, gradient,
#                            vorticity (curl) and Q-criterion
#
# WHAT YOU WILL LEARN
#
#   - how to make a new field from existing ones and from the mesh
#     coordinates with VisIt expressions (DefineVectorExpression,
#     DefineScalarExpression, coord())
#   - how to compute a gradient, a curl (vorticity) and the Q-criterion with
#     the built-in expression functions
#   - how to find vortex cores: where Q-criterion is positive, rotation
#     outweighs strain
#   - how to check a derived field against a value you know, before you
#     trust a picture of it
#
# WHY IT IS TESTED
#
#   Derived fields are where a visualization turns into analysis, and the
#   expression functions behind them (gradient's differencing, curl,
#   q_criterion's arguments) are easy to get subtly wrong. The vortex here
#   is built from a formula, so its vorticity and Q-criterion are known
#   exactly: on its axis the vorticity's z component is 2 and Q is 1. Those
#   values, and the fact that ex04's gradient field has no vorticity at all
#   (the curl of a gradient is zero), are asserted and kept in a CSV the
#   harness compares.
#
# WHAT IT ASSERTS
#
#   The largest vorticity z component and the largest Q match the exact
#   values at the grid points nearest the vortex axis (about 2 and 1) within
#   3%; the vorticity's x and y components are zero; the curl of ex04's
#   "grad" field is zero compared with the field itself; the Q-criterion
#   isosurface is not empty; the gradient of hardyglobal has a positive
#   magnitude. Images of the vorticity slice and the Q-criterion isosurface
#   are compared against the baselines.
#
# DATA
#
#   data/noise.silo, mesh "Mesh" (50 x 50 x 50 nodes over -10..10 on every
#   axis): the nodal scalar "hardyglobal" and the vector field "grad" that
#   ex04 traces streamlines through. The vortex is computed from the node
#   coordinates on the same mesh.
#
# RUNNING IT
#
#   visit -noconfig -cli -nowin -s ex15_visitDerivedFields.py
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


VIGNETTE = "ex15_visitDerivedFields"
TOOL = "VisIt"

# The vortex: v = (-y, x, 0) * exp(-(x^2 + y^2) / WIDTH), the same field as
# ex15_pvDerivedFields. With f the exponential, its vorticity is
# (0, 0, 2 f (1 - r^2 / WIDTH)) and its Q-criterion f^2 (1 - 2 r^2 / WIDTH)
# on the diagonal x = y: 2 and 1 on the axis itself. No node lies on the
# axis (50 nodes over 20 put the nearest at x = y = +-0.204), so the checks
# compare the largest values with the exact ones at those nearest nodes.
WIDTH = 20.0
GAUSS = "exp(-(coord(Mesh)[0]*coord(Mesh)[0] + coord(Mesh)[1]*coord(Mesh)[1]) / {0})".format(
    WIDTH
)
EXPRESSIONS = (
    # name, kind, definition
    (
        "velocity",
        "vector",
        "{{-coord(Mesh)[1]*{0}, coord(Mesh)[0]*{0}, 0.0*coord(Mesh)[2]}}".format(GAUSS),
    ),
    ("vorticity", "vector", "curl(velocity)"),
    ("vorticity_x", "scalar", "vorticity[0]"),
    ("vorticity_y", "scalar", "vorticity[1]"),
    ("vorticity_z", "scalar", "vorticity[2]"),
    ("speed", "scalar", "magnitude(velocity)"),
    # q_criterion takes the gradients of the three velocity components.
    (
        "q_criterion",
        "scalar",
        "q_criterion(gradient(velocity[0]), gradient(velocity[1]), gradient(velocity[2]))",
    ),
    ("grad_magnitude", "scalar", "magnitude(grad)"),
    ("grad_curl_magnitude", "scalar", "magnitude(curl(grad))"),
    ("steepness", "scalar", "magnitude(gradient(hardyglobal))"),
)
# The finite-difference gradient on a 0.41 spacing reads a little low at
# the core; 3% covers it with room to spare.
RELATIVE_TOLERANCE = 0.03
Q_ISOVALUE = 0.25

SUMMARY_CSV = "{0}_summary.csv".format(VIGNETTE)
SUMMARY_COLUMNS = ("quantity", "minimum", "maximum")


def exact_at_nearest_node(spacing):
    """Exact vorticity z and Q at the nodes nearest the axis."""
    half = spacing / 2.0
    r2 = 2.0 * half * half
    f = math.exp(-r2 / WIDTH)
    return 2.0 * f * (1.0 - r2 / WIDTH), f * f * (1.0 - 2.0 * r2 / WIDTH)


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


def value_range(variable):
    """(min, max) of a variable over the actual data, via the active plot."""
    ChangeActivePlotsVar(variable)
    DrawPlots()
    minmax = query_value("MinMax", use_actual_data=1)
    return [float(minmax[0]), float(minmax[1])]


def configure_annotations():
    annotation = AnnotationAttributes()
    annotation.userInfoFlag = 0
    annotation.databaseInfoFlag = 0
    annotation.legendInfoFlag = 0
    annotation.axes3D.visible = 0
    annotation.axes3D.triadFlag = 0
    annotation.axes3D.bboxFlag = 1
    annotation.backgroundMode = annotation.Solid
    annotation.backgroundColor = (23, 26, 31, 255)
    annotation.foregroundColor = (204, 204, 204, 255)
    SetAnnotationAttributes(annotation)


def save_attributes(ctx, filename):
    save_atts = SaveWindowAttributes()
    save_atts.family = 0
    save_atts.format = save_atts.PNG
    save_atts.width = ctx.args.image_width
    save_atts.height = ctx.args.image_height
    save_atts.resConstraint = save_atts.NoConstraint
    save_atts.outputToCurrentDirectory = 0
    save_atts.outputDirectory = ctx.output_dir
    save_atts.fileName = filename
    return save_atts


def pseudocolor(ctx, rng):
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
    atts.minFlag, atts.min = 1, float(rng[0])
    atts.maxFlag, atts.max = 1, float(rng[1])
    SetPlotOptions(atts)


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
    SetSaveWindowAttributes(save_attributes(ctx, image_name))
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
    rows = []

    with ctx.phase("read"):
        if not OpenDatabase(path, 0):
            raise vc.VignetteError("OpenDatabase failed for {0}".format(path))
    # Expressions are defined once and then used like any variable in the
    # file: in plots, operators and queries.
    for name, kind, definition in EXPRESSIONS:
        if kind == "vector":
            DefineVectorExpression(name, definition)
        else:
            DefineScalarExpression(name, definition)

    AddPlot("Pseudocolor", "hardyglobal", 1, 0)
    configure_annotations()
    DrawPlots()
    extents = [float(v) for v in query_value("SpatialExtents", use_actual_data=1)]
    nodes = int(query_value("NumNodes", use_actual_data=1))
    per_axis = int(round(nodes ** (1.0 / 3.0)))
    spacing = (extents[1] - extents[0]) / (per_axis - 1)
    expected_vort_z, expected_q = exact_at_nearest_node(spacing)
    ctx.log(
        "exact at the nodes nearest the axis: vorticity z {0:.4f}, Q {1:.4f}".format(
            expected_vort_z, expected_q
        )
    )

    with ctx.phase("derived"):
        vort_x = value_range("vorticity_x")
        vort_y = value_range("vorticity_y")
        vort_z = value_range("vorticity_z")
        q_range = value_range("q_criterion")
        speed = value_range("speed")
        curl_max = value_range("grad_curl_magnitude")[1]
        grad_max = value_range("grad_magnitude")[1]
        steep = value_range("steepness")
    ctx.log("vorticity z range {0}, Q range {1}".format(vort_z, q_range))
    ctx.log(
        "ex04's grad: |grad| up to {0}, |curl grad| up to {1}".format(
            grad_max, curl_max
        )
    )

    ctx.assert_close(
        "vortex: largest vorticity z component is the exact one",
        vort_z[1],
        expected_vort_z,
        RELATIVE_TOLERANCE * expected_vort_z,
        "exact 2 f (1 - r^2/{0}) at the nearest nodes".format(WIDTH),
    )
    side = max(abs(v) for v in vort_x + vort_y)
    ctx.assert_true(
        "vortex: vorticity has no x or y component",
        side < 1e-6 * expected_vort_z,
        "largest |x| or |y| component {0}".format(side),
    )
    ctx.assert_close(
        "vortex: largest Q-criterion is the exact one",
        q_range[1],
        expected_q,
        RELATIVE_TOLERANCE * expected_q,
        "exact f^2 (1 - 2 r^2/{0}) at the nearest nodes".format(WIDTH),
    )
    ctx.assert_true(
        "ex04's gradient field has no vorticity",
        curl_max < 1e-4 * grad_max,
        "|curl| {0} against |grad| {1}".format(curl_max, grad_max),
    )
    ctx.assert_true(
        "hardyglobal gradient has a positive magnitude",
        steep[1] > 0.0,
        "magnitude range {0}".format(steep),
    )
    rows.append({"quantity": "vorticity_z", "minimum": vort_z[0], "maximum": vort_z[1]})
    rows.append(
        {"quantity": "q_criterion", "minimum": q_range[0], "maximum": q_range[1]}
    )
    # No summary row for it: the curl of a gradient is roundoff (about 1e-6)
    # and moves with the build, so it is checked above to be small, not
    # compared against a blessed value.
    rows.append(
        {
            "quantity": "hardyglobal_gradient_magnitude",
            "minimum": steep[0],
            "maximum": steep[1],
        }
    )

    # -- pictures ---------------------------------------------------------------
    ChangeActivePlotsVar("vorticity_z")
    pseudocolor(ctx, vort_z)
    AddOperator("Slice")
    cut = SliceAttributes()
    cut.originType = cut.Point
    cut.originPoint = (0.0, 0.0, 0.0)
    cut.axisType = cut.ZAxis
    cut.project2d = 0
    SetOperatorOptions(cut)
    DrawPlots()
    save_picture(ctx, "vorticity")
    RemoveLastOperator()

    ChangeActivePlotsVar("speed")
    pseudocolor(ctx, speed)
    AddOperator("Isosurface")
    iso = IsosurfaceAttributes()
    iso.contourMethod = iso.Value
    iso.contourValue = (Q_ISOVALUE,)
    iso.variable = "q_criterion"
    SetOperatorOptions(iso)
    with ctx.phase("q_isosurface"):
        DrawPlots()
    core_zones = int(query_value("NumZones", use_actual_data=1))
    ctx.assert_true(
        "Q-criterion isosurface at {0} is not empty".format(Q_ISOVALUE),
        core_zones > 0,
        "{0} zones".format(core_zones),
    )
    save_picture(ctx, "qcriterion")
    DeleteAllPlots()
    CloseDatabase(path)

    summary = ctx.add_numeric_extract(SUMMARY_CSV, key_columns=["quantity"])
    with open(summary, "w") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    ctx.add_metric("q_isosurface_cells", core_zones)


def main():
    args = vc.parse_args(
        VIGNETTE,
        TOOL,
        description="Expressions, gradient, curl and Q-criterion, checked "
        "against a vortex whose values are known exactly.",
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
