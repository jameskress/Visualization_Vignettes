#
# Visualization Vignettes
#
# ex15_pvDerivedFields -- derived quantities: calculator, gradient, vorticity
#                         and Q-criterion
#
# WHAT YOU WILL LEARN
#
#   - how to make a new field from existing ones and from the point
#     coordinates with the Calculator
#   - how to compute a gradient, and from a vector field its vorticity and
#     Q-criterion, with the Gradient filter
#   - how to find vortex cores: where Q-criterion is positive, rotation
#     outweighs strain
#   - how to check a derived field against a value you know, before you
#     trust a picture of it
#
# WHY IT IS TESTED
#
#   Derived fields are where a visualization turns into analysis, and they
#   are computed by filters whose options and defaults move between ParaView
#   releases (the Gradient filter replaced GradientOfUnstructuredDataSet, and
#   its output array names changed). The vortex here is built from a formula,
#   so its vorticity and Q-criterion are known exactly: on its axis the
#   vorticity's z component is 2 and Q is 1. Those values, and the fact that
#   ex04's gradient field has no vorticity at all (the curl of a gradient is
#   zero), are asserted and kept in a CSV the harness compares.
#
# WHAT IT ASSERTS
#
#   The largest vorticity z component and the largest Q match the exact
#   values at the grid points nearest the vortex axis (about 2 and 1) within
#   3%; the vorticity's x and y components are zero; the vorticity of
#   ex04's "grad" field is zero compared with the field itself; Q is positive
#   in the vortex core and its isosurface is not empty; the gradient of
#   hardyglobal has three components and a positive magnitude. Images of the
#   vorticity slice and the Q-criterion isosurface are compared against the
#   baselines.
#
# DATA
#
#   data/noise.silo, mesh "Mesh" (50 x 50 x 50 points over -10..10 on every
#   axis): the point scalar "hardyglobal" and the vector field "grad" that
#   ex04 traces streamlines through. The vortex is computed from the point
#   coordinates on the same grid.
#
# RUNNING IT
#
#   pvbatch --force-offscreen-rendering ex15_pvDerivedFields.py
#
# Author: James Kress, <james@jameskress.com>
#
import builtins
import csv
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


VIGNETTE = "ex15_pvDerivedFields"
TOOL = "ParaView"

# The vortex: v = (-y, x, 0) * exp(-(x^2 + y^2) / WIDTH). With f the
# exponential, its vorticity is (0, 0, 2 f (1 - r^2 / WIDTH)) and its
# Q-criterion f^2 (1 - 2 r^2 / WIDTH) on the diagonal x = y: 2 and 1 on the
# axis itself. No grid point lies on the axis here (50 points over 20 put the
# nearest at x = y = +-0.204), so the checks compare the largest values with
# the exact ones at those nearest points.
WIDTH = 20.0
VORTEX = (
    "(-coordsY*iHat + coordsX*jHat + 0*kHat)"
    " * exp(-(coordsX*coordsX + coordsY*coordsY) / {0})".format(WIDTH)
)
# The finite-difference gradient on a 0.41 spacing reads 1-2% low at the
# core (measured: vorticity 0.8%, Q 1.6% with ParaView 6.2.1).
RELATIVE_TOLERANCE = 0.03


def exact_at_nearest_point(spacing):
    """Exact vorticity z and Q at the grid points nearest the axis."""
    import math

    half = spacing / 2.0
    r2 = 2.0 * half * half
    f = math.exp(-r2 / WIDTH)
    return 2.0 * f * (1.0 - r2 / WIDTH), f * f * (1.0 - 2.0 * r2 / WIDTH)


Q_ISOVALUE = 0.25

SUMMARY_CSV = "{0}_summary.csv".format(VIGNETTE)
SUMMARY_COLUMNS = ("quantity", "minimum", "maximum")


def build_view(ctx):
    view = GetActiveViewOrCreate("RenderView")
    view.ViewSize = [ctx.args.image_width, ctx.args.image_height]
    view.ShowAnnotation = False
    view.OrientationAxesVisibility = 0
    view.UseColorPaletteForBackground = 0
    view.BackgroundColorMode = "Single Color"
    view.Background = [0.09, 0.10, 0.12]
    return view


def place_camera(view):
    view.CameraPosition = [0.0, 0.0, 1.0]
    view.CameraFocalPoint = [0.0, 0.0, 0.0]
    view.CameraViewUp = [0.0, 1.0, 0.0]
    ResetCamera(view)
    camera = GetActiveCamera()
    camera.Azimuth(35.0)
    camera.Elevation(25.0)
    ResetCamera(view)


def colour(display, view, association, array, component, value_range, ctx):
    ColorBy(display, (association, array, component))
    display.SetScalarBarVisibility(view, False)
    # Rescale after ColorBy: Show and ColorBy rescale the lookup table to the
    # data on their own, which would undo an earlier rescale.
    lut = GetColorTransferFunction(array)
    if component == "Magnitude":
        lut.VectorMode = "Magnitude"
    else:
        lut.VectorMode = "Component"
        lut.VectorComponent = {"X": 0, "Y": 1, "Z": 2}[component]
    vc.apply_color_preset(lut, ("Viridis", "Viridis (matplotlib)"), ctx)
    lut.RescaleTransferFunction(float(value_range[0]), float(value_range[1]))


def component_range(proxy, array, component):
    """(min, max) of one component (0, 1, 2) or -1 for the magnitude."""
    return [float(v) for v in proxy.PointData[array].GetRange(component)]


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
    box = Outline(registrationName="ex15_outline", Input=source)
    display = Show(box, view)
    # An outline carries no arrays, so it draws in its solid colour.
    display.AmbientColor = [0.8, 0.8, 0.8]
    display.DiffuseColor = [0.8, 0.8, 0.8]
    return box


def run(ctx):
    paraview.simple._DisableFirstRenderCameraReset()
    path = ctx.dataset("noise_silo")
    rows = []

    with ctx.phase("read"):
        reader = VisItSiloReader(registrationName="noise.silo", FileName=[path])
        reader.MeshStatus = ["Mesh"]
        reader.PointArrayStatus = ["hardyglobal", "grad"]
        reader.CellArrayStatus = []
        reader.MaterialStatus = []
        # One grid instead of the reader's multiblock.
        grid = MergeBlocks(registrationName="ex15_grid", Input=reader)
        UpdatePipeline(proxy=grid)

    # -- 1. Calculator: a new field from the coordinates ------------------------
    # coordsX, coordsY, coordsZ are the point coordinates; iHat, jHat, kHat
    # the unit vectors, so this expression makes a vector at every point.
    with ctx.phase("calculator"):
        vortex = Calculator(registrationName="ex15_velocity", Input=grid)
        vortex.ResultArrayName = "velocity"
        vortex.Function = VORTEX
        UpdatePipeline(proxy=vortex)

    # -- 2. Gradient, vorticity and Q-criterion of the velocity ------------------
    # One pass of the Gradient filter gives the velocity gradient (a 3 x 3
    # tensor per point), its curl (vorticity) and Q-criterion:
    # Q = (|rotation|^2 - |strain|^2) / 2, positive where the flow spins
    # faster than it stretches, which is the usual definition of a vortex core.
    with ctx.phase("gradient"):
        flow = Gradient(registrationName="ex15_flow", Input=vortex)
        flow.ScalarArray = ["POINTS", "velocity"]
        flow.ResultArrayName = "velocity_gradient"
        flow.ComputeVorticity = 1
        flow.VorticityArrayName = "vorticity"
        flow.ComputeQCriterion = 1
        flow.QCriterionArrayName = "q_criterion"
        UpdatePipeline(proxy=flow)

    # MergeBlocks gives an unstructured grid, which has no extent, so the
    # spacing comes from the point count: a cube of n x n x n points.
    info = grid.GetDataInformation()
    bounds = info.GetBounds()
    per_axis = int(round(info.GetNumberOfPoints() ** (1.0 / 3.0)))
    spacing = (bounds[1] - bounds[0]) / (per_axis - 1)
    expected_vort_z, expected_q = exact_at_nearest_point(spacing)
    ctx.log(
        "exact at the points nearest the axis: vorticity z {0:.4f}, Q {1:.4f}".format(
            expected_vort_z, expected_q
        )
    )
    vort_x = component_range(flow, "vorticity", 0)
    vort_y = component_range(flow, "vorticity", 1)
    vort_z = component_range(flow, "vorticity", 2)
    q_range = component_range(flow, "q_criterion", 0)
    ctx.log("vorticity z range {0}, Q range {1}".format(vort_z, q_range))
    ctx.assert_close(
        "vortex: largest vorticity z component is the exact one",
        vort_z[1],
        expected_vort_z,
        RELATIVE_TOLERANCE * expected_vort_z,
        "exact 2 f (1 - r^2/{0}) at the nearest points".format(WIDTH),
    )
    side = builtins.max(builtins.abs(v) for v in vort_x + vort_y)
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
        "exact f^2 (1 - 2 r^2/{0}) at the nearest points".format(WIDTH),
    )
    rows.append({"quantity": "vorticity_z", "minimum": vort_z[0], "maximum": vort_z[1]})
    rows.append(
        {"quantity": "q_criterion", "minimum": q_range[0], "maximum": q_range[1]}
    )

    # -- 3. A gradient field has no vorticity -------------------------------------
    # ex04 traces streamlines through "grad", which is itself a gradient (of a
    # scalar like hardyglobal), and the curl of a gradient is zero. Any
    # vorticity here is roundoff, a useful check on the filter and the data.
    with ctx.phase("gradient_field_curl"):
        swirl = Gradient(registrationName="ex15_grad_curl", Input=grid)
        swirl.ScalarArray = ["POINTS", "grad"]
        swirl.ComputeGradient = 0
        swirl.ComputeVorticity = 1
        swirl.VorticityArrayName = "grad_vorticity"
        UpdatePipeline(proxy=swirl)
    curl_max = component_range(swirl, "grad_vorticity", -1)[1]
    grad_max = component_range(swirl, "grad", -1)[1]
    ctx.log(
        "ex04's grad: |grad| up to {0}, |curl grad| up to {1}".format(
            grad_max, curl_max
        )
    )
    ctx.assert_true(
        "ex04's gradient field has no vorticity",
        curl_max < 1e-4 * grad_max,
        "|curl| {0} against |grad| {1}".format(curl_max, grad_max),
    )
    # No summary row for it: the curl of a gradient is roundoff (about 1e-6)
    # and moves with the build, so it is checked above to be small, not
    # compared against a blessed value.

    # -- 4. Gradient of a scalar, and its magnitude --------------------------------
    with ctx.phase("scalar_gradient"):
        slope = Gradient(registrationName="ex15_slope", Input=grid)
        slope.ScalarArray = ["POINTS", "hardyglobal"]
        slope.ResultArrayName = "hardyglobal_gradient"
        UpdatePipeline(proxy=slope)
        # The Calculator also works on vectors: mag() is the length.
        steepness = Calculator(registrationName="ex15_steepness", Input=slope)
        steepness.ResultArrayName = "steepness"
        steepness.Function = "mag(hardyglobal_gradient)"
        UpdatePipeline(proxy=steepness)
    components = steepness.PointData["hardyglobal_gradient"].GetNumberOfComponents()
    steep = component_range(steepness, "steepness", 0)
    ctx.assert_true(
        "hardyglobal gradient: three components and a positive magnitude",
        components == 3 and steep[1] > 0.0,
        "{0} components, magnitude range {1}".format(components, steep),
    )
    rows.append(
        {
            "quantity": "hardyglobal_gradient_magnitude",
            "minimum": steep[0],
            "maximum": steep[1],
        }
    )

    view = build_view(ctx)

    # -- pictures ---------------------------------------------------------------
    middle = Slice(registrationName="ex15_slice", Input=flow)
    middle.SliceType = "Plane"
    middle.SliceType.Origin = [0.0, 0.0, 0.0]
    middle.SliceType.Normal = [0.0, 0.0, 1.0]
    middle.Triangulatetheslice = 0
    display = Show(middle, view)
    colour(display, view, "POINTS", "vorticity", "Z", vort_z, ctx)
    box = outline(view, grid)
    save_picture(ctx, view, "vorticity", [middle, box])

    with ctx.phase("q_isosurface"):
        cores = Contour(registrationName="ex15_cores", Input=flow)
        cores.ContourBy = ["POINTS", "q_criterion"]
        cores.Isosurfaces = [Q_ISOVALUE]
        cores.ComputeScalars = 1
        UpdatePipeline(proxy=cores)
    core_cells = int(cores.GetDataInformation().GetNumberOfCells())
    ctx.assert_true(
        "Q-criterion isosurface at {0} is not empty".format(Q_ISOVALUE),
        core_cells > 0,
        "{0} cells".format(core_cells),
    )
    display = Show(cores, view)
    speed = component_range(flow, "velocity", -1)
    colour(display, view, "POINTS", "velocity", "Magnitude", speed, ctx)
    box = outline(view, grid)
    save_picture(ctx, view, "qcriterion", [cores, box])

    summary = ctx.add_numeric_extract(SUMMARY_CSV, key_columns=["quantity"])
    with open(summary, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    ctx.add_metric("q_isosurface_cells", core_cells)


def main():
    args = vc.parse_args(
        VIGNETTE,
        TOOL,
        description="Calculator, gradient, vorticity and Q-criterion, checked "
        "against a vortex whose values are known exactly.",
    )
    ctx = vc.VignetteContext(VIGNETTE, TOOL, args, script_dir=SCRIPT_DIR)
    try:
        run(ctx)
    except Exception as exc:  # noqa: BLE001 - a vignette must report, not raise
        return ctx.abort(exc)
    return ctx.finish()


if __name__ == "__main__":
    vc.exit_vignette(main())
