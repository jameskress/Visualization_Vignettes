#
# Visualization Vignettes
#
# ex03_pvIsosurfaceAnimation -- sweep an isosurface value and render each frame
#
# WHAT YOU WILL LEARN
#
#   - how to read a Silo file (VisItSiloReader) and contour it
#   - how to sweep a filter parameter in a loop and save one frame per value,
#     the pattern behind any parameter study
#
# Reads a Silo database, contours it at a sequence of isovalues, and
# renders one frame per value before encoding a movie. A good template
# for any parameter sweep that produces a frame per step.
#
# RUNNING IT
#
#   Locally:
#     pvbatch --force-offscreen-rendering ex03_pvIsosurfaceAnimation.py
#
#   Through the harness:
#     python3 Testing/test_suite.py ../ --test_type ParaView --machine_name my-machine
#
#   On a cluster:
#     sbatch ex03_ibex_runScript.sbat
#     sbatch ex03_shaheen_runScript.sbat
#
#   Run with --help to see every accepted flag. All vignettes share one CLI:
#   --machine/--nodes/--ranks/--partition/--walltime select where and how
#   wide to run, --image-width/--image-height size the output, --data-dir
#   points at the static datasets.
#
# OUTPUT
#
#   Images land in ./output. A structured results JSON is written to
#   ./Testing/ex03_pvIsosurfaceAnimation_results.json for the harness to compare numerically,
#   alongside the existing image and known_good_value.txt comparisons.
#
# Author: James Kress, <james@jameskress.com>
#
import os
import sys
import paraview
import subprocess
from paraview.simple import *

paraview.compatibility.major = 5
paraview.compatibility.minor = 13


# --------------------------------------------------------------------------
# Shared vignette scaffolding: CLI parsing, logging, structured results.
# Added without altering the pipeline below, so every committed baseline --
# images and known_good_value.txt alike -- keeps passing unchanged.
# --------------------------------------------------------------------------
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

VIGNETTE = "ex03_pvIsosurfaceAnimation"
TOOL = "ParaView"

_args = vc.parse_args(
    VIGNETTE, TOOL, description="sweep an isosurface value and render each frame"
)
ctx = vc.VignetteContext(VIGNETTE, TOOL, _args, script_dir=SCRIPT_DIR)

# This vignette writes its images through literal "<script-dir>/output" paths
# in the pipeline below. Rewriting all of them would mean touching hundreds of
# lines and re-blessing every baseline, so --output-dir is pinned instead and
# the caller is told rather than being silently ignored.
_fixed_output = os.path.join(SCRIPT_DIR, "output")
if os.path.abspath(ctx.output_dir) != _fixed_output:
    ctx.warn(
        "--output-dir is not honoured by this vignette; images are written "
        "to " + _fixed_output
    )
    ctx.output_dir = _fixed_output
os.makedirs(ctx.output_dir, exist_ok=True)

# Silo is read through ParaView's VisIt bridge, an optional build component
# (PARAVIEW_ENABLE_VISITBRIDGE). A build without it has no VisItSiloReader at
# all, which is a property of that install rather than a regression, so say so
# and stop instead of dying on a NameError further down.
if "VisItSiloReader" not in globals():
    ctx.skip(
        "this ParaView has no VisItSiloReader: it was built without the VisIt "
        "bridge (PARAVIEW_ENABLE_VISITBRIDGE), which this vignette needs to "
        "read Silo"
    )
# --------------------------------------------------------------------------

print("Running ParaView example script: ", sys.argv[0], "\n")

# Get directory of this script
script_dir = os.path.abspath(os.path.dirname(__file__))
print("Running script from: ", script_dir)

# disable automatic camera reset on 'Show'
paraview.simple._DisableFirstRenderCameraReset()

# create a new 'VisItSiloReader'
noisesilo = VisItSiloReader(
    registrationName="noise.silo", FileName=[script_dir + "/../../data/noise.silo"]
)
noisesilo.MeshStatus = ["Mesh"]
noisesilo.MaterialStatus = []
noisesilo.CellArrayStatus = []
noisesilo.PointArrayStatus = []

# Properties modified on noisesilo
noisesilo.MeshStatus = ["Mesh", "Mesh2D", "PointMesh"]
noisesilo.MaterialStatus = ["1 air", "2 chrome"]
noisesilo.CellArrayStatus = ["airVf", "airVfGradient", "chromeVf"]
noisesilo.PointArrayStatus = [
    "PointVar",
    "grad",
    "hardyglobal",
    "hgslice",
    "radial",
    "shepardglobal",
    "tensor_comps/grad_tensor_ii",
    "tensor_comps/grad_tensor_ij",
    "tensor_comps/grad_tensor_ik",
    "tensor_comps/grad_tensor_ji",
    "tensor_comps/grad_tensor_jj",
    "tensor_comps/grad_tensor_jk",
    "tensor_comps/grad_tensor_ki",
    "tensor_comps/grad_tensor_kj",
    "tensor_comps/grad_tensor_kk",
    "x",
]

# get active view
renderView1 = GetActiveViewOrCreate("RenderView")
renderView1.ShowAnnotation = False  # Disables render view annotations

# show data in view
noisesiloDisplay = Show(noisesilo, renderView1, "GeometryRepresentation")

# trace defaults for the display properties.
noisesiloDisplay.Representation = "Surface"
noisesiloDisplay.ColorArrayName = [None, ""]
noisesiloDisplay.SelectTCoordArray = "None"
noisesiloDisplay.SelectNormalArray = "None"
noisesiloDisplay.SelectTangentArray = "None"
noisesiloDisplay.OSPRayScaleArray = "PointVar"
noisesiloDisplay.OSPRayScaleFunction = "PiecewiseFunction"
noisesiloDisplay.SelectOrientationVectors = "None"
noisesiloDisplay.ScaleFactor = 2.0
noisesiloDisplay.SelectScaleArray = "None"
noisesiloDisplay.GlyphType = "Arrow"
noisesiloDisplay.GlyphTableIndexArray = "None"
noisesiloDisplay.GaussianRadius = 0.1
noisesiloDisplay.SetScaleArray = ["POINTS", "PointVar"]
noisesiloDisplay.ScaleTransferFunction = "PiecewiseFunction"
noisesiloDisplay.OpacityArray = ["POINTS", "PointVar"]
noisesiloDisplay.OpacityTransferFunction = "PiecewiseFunction"
noisesiloDisplay.DataAxesGrid = "GridAxesRepresentation"
noisesiloDisplay.PolarAxes = "PolarAxesRepresentation"
noisesiloDisplay.SelectInputVectors = ["POINTS", "grad"]
noisesiloDisplay.WriteLog = ""

# init the 'PiecewiseFunction' selected for 'ScaleTransferFunction'
noisesiloDisplay.ScaleTransferFunction.Points = [
    1.0779780149459839,
    0.0,
    0.5,
    0.0,
    5.925835132598877,
    1.0,
    0.5,
    0.0,
]

# init the 'PiecewiseFunction' selected for 'OpacityTransferFunction'
noisesiloDisplay.OpacityTransferFunction.Points = [
    1.0779780149459839,
    0.0,
    0.5,
    0.0,
    5.925835132598877,
    1.0,
    0.5,
    0.0,
]

# reset view to fit data
renderView1.ResetCamera(False)

# get the material library
materialLibrary1 = GetMaterialLibrary()

# update the view to ensure updated data information
renderView1.Update()

# set scalar coloring
ColorBy(noisesiloDisplay, ("FIELD", "vtkBlockColors"))

# show color bar/color legend
noisesiloDisplay.SetScalarBarVisibility(renderView1, True)

# get color transfer function/color map for 'vtkBlockColors'
vtkBlockColorsLUT = GetColorTransferFunction("vtkBlockColors")

# get opacity transfer function/opacity map for 'vtkBlockColors'
vtkBlockColorsPWF = GetOpacityTransferFunction("vtkBlockColors")

# get 2D transfer function for 'vtkBlockColors'
vtkBlockColorsTF2D = GetTransferFunction2D("vtkBlockColors")

# set scalar coloring
ColorBy(noisesiloDisplay, ("POINTS", "hardyglobal"))

# Hide the scalar bar for this color map if no visible data is colored by it.
HideScalarBarIfNotNeeded(vtkBlockColorsLUT, renderView1)

# rescale color and/or opacity maps used to include current data range
noisesiloDisplay.RescaleTransferFunctionToDataRange(True, False)

# show color bar/color legend
noisesiloDisplay.SetScalarBarVisibility(renderView1, True)

# get color transfer function/color map for 'hardyglobal'
hardyglobalLUT = GetColorTransferFunction("hardyglobal")

# get opacity transfer function/opacity map for 'hardyglobal'
hardyglobalPWF = GetOpacityTransferFunction("hardyglobal")

# create a new 'Contour'
contour1 = Contour(registrationName="Contour1", Input=noisesilo)
contour1.ContourBy = ["POINTS", "hardyglobal"]
contour1.Isosurfaces = [3.49259752035141]
contour1.PointMergeMethod = "Uniform Binning"

# create folder to store images
saveDir = script_dir + "/output"
try:
    os.mkdir(saveDir)
except FileExistsError:
    pass

# walk over a range of iso values
for i in range(35):
    # Properties modified on contour1
    contour1.Isosurfaces = [2 + 0.1 * i]

    # show data in view
    contour1Display = Show(contour1, renderView1, "GeometryRepresentation")

    # trace defaults for the display properties.
    contour1Display.Representation = "Surface"
    contour1Display.ColorArrayName = ["POINTS", "hardyglobal"]
    contour1Display.LookupTable = hardyglobalLUT
    contour1Display.SelectTCoordArray = "None"
    # The contour's point normals are called "Normals" up to ParaView 6.1 and
    # "Gradients" in 6.2 for this rectilinear input: the same unit vectors at
    # the same points, only renamed. Naming one that does not exist silently
    # falls back to flat shading, which on 6.2 turned every surface faceted
    # (1-2% of the frame against the baseline). Use whichever this ParaView
    # produced.
    contour1.UpdatePipeline()
    contour_arrays = contour1.PointData.keys()
    contour1Display.SelectNormalArray = (
        "Normals"
        if "Normals" in contour_arrays
        else "Gradients"
        if "Gradients" in contour_arrays
        else "None"
    )
    contour1Display.SelectTangentArray = "None"
    contour1Display.OSPRayScaleArray = "hardyglobal"
    contour1Display.OSPRayScaleFunction = "PiecewiseFunction"
    contour1Display.SelectOrientationVectors = "None"
    contour1Display.ScaleFactor = 2.0
    contour1Display.SelectScaleArray = "hardyglobal"
    contour1Display.GlyphType = "Arrow"
    contour1Display.GlyphTableIndexArray = "hardyglobal"
    contour1Display.GaussianRadius = 0.1
    contour1Display.SetScaleArray = ["POINTS", "hardyglobal"]
    contour1Display.ScaleTransferFunction = "PiecewiseFunction"
    contour1Display.OpacityArray = ["POINTS", "hardyglobal"]
    contour1Display.OpacityTransferFunction = "PiecewiseFunction"
    contour1Display.DataAxesGrid = "GridAxesRepresentation"
    contour1Display.PolarAxes = "PolarAxesRepresentation"

    # init the 'PiecewiseFunction' selected for 'ScaleTransferFunction'
    contour1Display.ScaleTransferFunction.Points = [
        1.6282219886779785,
        0.0,
        0.5,
        0.0,
        5.889651775360107,
        1.0,
        0.5,
        0.0,
    ]

    # init the 'PiecewiseFunction' selected for 'OpacityTransferFunction'
    contour1Display.OpacityTransferFunction.Points = [
        1.6282219886779785,
        0.0,
        0.5,
        0.0,
        5.889651775360107,
        1.0,
        0.5,
        0.0,
    ]

    # hide data in view
    Hide(noisesilo, renderView1)

    # show color bar/color legend
    contour1Display.SetScalarBarVisibility(renderView1, True)

    # update the view to ensure updated data information
    renderView1.Update()

    # get layout
    layout1 = GetLayout()

    # layout/tab size in pixels
    layout1.SetSize(2027, 1268)

    # current camera placement for renderView1
    renderView1.CameraPosition = [
        49.0381653030622,
        3.083657606729836,
        -45.433581947240924,
    ]
    renderView1.CameraViewUp = [
        -0.018686825287978125,
        0.9986910201150085,
        0.047613536964819486,
    ]
    renderView1.CameraParallelScale = 17.320508075688775

    print("Saving Image ", i, " of 35")

    # save screenshot
    SaveScreenshot(
        script_dir + "/output/ex03_contour_%04d.png" % i,
        renderView1,
        ImageResolution=[4054, 2536],
    )

# Movie encoding is skipped on a cluster, where ffmpeg is often absent
# from the compute image. Previously selected by a bare positional
# argument; now driven by the shared --machine flag.
runningOnIbex = "no" if ctx.args.machine == "local" else "ibex"

if runningOnIbex != "ibex":
    print("Generating movie using ffmpeg\n")
    # ffmpeg create video
    imageLoc = script_dir + "/output/ex03_contour_%04d.png"
    movieLoc = script_dir + "/ex03_pvIsosurfaceAnimationout.mp4"
    cmd = (
        "ffmpeg -f image2 -framerate 6 -i "
        + imageLoc
        + " -qmin 1 -qmax 2 -g 100 -an -vcodec mpeg4 -flags +mv4+aic "
        + movieLoc
        + " -y"
    )
    subprocess.call(cmd, shell=True)


print("\nFinished ParaView example script\n")


# --------------------------------------------------------------------------
# Structured results and a real exit code.
#
# The assertion is deliberately conservative -- it checks only that every
# image already blessed as a baseline was produced again. That cannot fail on
# a setup where this vignette works today, and it does catch the failure the
# old harness could not see at all: a vignette that silently stops emitting a
# frame.
# --------------------------------------------------------------------------
ctx.assert_baselined_images_present()
vc.exit_vignette(ctx.finish())
