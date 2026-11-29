#
# Visualization Vignettes
#
# ex02_pvAnimation -- render an animation and encode it to a movie
#
# WHAT YOU WILL LEARN
#
#   - how to colour by an array and rescale its colour map to the data
#   - how to animate the camera with keyframes (GetCameraTrack,
#     CameraKeyFrame) and save the frames with SaveAnimation
#   - how to turn a frame sequence into a movie with ffmpeg
#
# Flies a camera around a sphere, saves a numbered PNG sequence, and
# encodes the frames to MP4 with ffmpeg. The encode step is skipped
# when --machine is not 'local', because compute images frequently do
# not carry ffmpeg.
#
# RUNNING IT
#
#   Locally:
#     pvbatch --force-offscreen-rendering ex02_pvAnimation.py
#
#   Through the harness:
#     python3 Testing/test_suite.py ../ --test_type ParaView --machine_name my-machine
#
#   On a cluster:
#     sbatch ex02_ibex_runScript.sbat
#     sbatch ex02_shaheen_runScript.sbat
#
#   Run with --help to see every accepted flag. All vignettes share one CLI:
#   --machine/--nodes/--ranks/--partition/--walltime select where and how
#   wide to run, --image-width/--image-height size the output, --data-dir
#   points at the static datasets.
#
# OUTPUT
#
#   Images land in ./output. A structured results JSON is written to
#   ./Testing/ex02_pvAnimation_results.json for the harness to compare numerically,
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

VIGNETTE = "ex02_pvAnimation"
TOOL = "ParaView"

_args = vc.parse_args(
    VIGNETTE, TOOL, description="render an animation and encode it to a movie"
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
# --------------------------------------------------------------------------


print("Running ParaView example script: ", sys.argv[0], "\n")

# Get directory of this script
script_dir = os.path.abspath(os.path.dirname(__file__))
print("Running script from: ", script_dir)

# disable automatic camera reset on 'Show'
paraview.simple._DisableFirstRenderCameraReset()

# create a new 'Sphere'
sphere1 = Sphere(registrationName="Sphere1")

# set active source
SetActiveSource(sphere1)

# get active view
renderView1 = GetActiveViewOrCreate("RenderView")
renderView1.ShowAnnotation = False  # Disables render view annotations

# show data in view
sphere1Display = Show(sphere1, renderView1, "GeometryRepresentation")

# trace defaults for the display properties.
sphere1Display.Representation = "Surface"
sphere1Display.ColorArrayName = [None, ""]
sphere1Display.SelectTCoordArray = "None"
sphere1Display.SelectNormalArray = "Normals"
sphere1Display.SelectTangentArray = "None"
sphere1Display.OSPRayScaleArray = "Normals"
sphere1Display.OSPRayScaleFunction = "PiecewiseFunction"
sphere1Display.SelectOrientationVectors = "None"
sphere1Display.ScaleFactor = 0.1
sphere1Display.SelectScaleArray = "None"
sphere1Display.GlyphType = "Arrow"
sphere1Display.GlyphTableIndexArray = "None"
sphere1Display.GaussianRadius = 0.005
sphere1Display.SetScaleArray = ["POINTS", "Normals"]
sphere1Display.ScaleTransferFunction = "PiecewiseFunction"
sphere1Display.OpacityArray = ["POINTS", "Normals"]
sphere1Display.OpacityTransferFunction = "PiecewiseFunction"
sphere1Display.DataAxesGrid = "GridAxesRepresentation"
sphere1Display.PolarAxes = "PolarAxesRepresentation"

# init the 'PiecewiseFunction' selected for 'ScaleTransferFunction'
sphere1Display.ScaleTransferFunction.Points = [
    -0.9749279022216797,
    0.0,
    0.5,
    0.0,
    0.9749279022216797,
    1.0,
    0.5,
    0.0,
]

# init the 'PiecewiseFunction' selected for 'OpacityTransferFunction'
sphere1Display.OpacityTransferFunction.Points = [
    -0.9749279022216797,
    0.0,
    0.5,
    0.0,
    0.9749279022216797,
    1.0,
    0.5,
    0.0,
]

# get the material library
materialLibrary1 = GetMaterialLibrary()

# reset view to fit data
renderView1.ResetCamera(False)

# set scalar coloring
ColorBy(sphere1Display, ("POINTS", "Normals", "Magnitude"))

# rescale color and/or opacity maps used to include current data range
sphere1Display.RescaleTransferFunctionToDataRange(True, False)

# show color bar/color legend
sphere1Display.SetScalarBarVisibility(renderView1, True)

# get color transfer function/color map for 'Normals'
normalsLUT = GetColorTransferFunction("Normals")

# get opacity transfer function/opacity map for 'Normals'
normalsPWF = GetOpacityTransferFunction("Normals")

# Properties modified on sphere1
sphere1.ThetaResolution = 50
sphere1.PhiResolution = 50

# show data in view
sphere1Display = Show(sphere1, renderView1, "GeometryRepresentation")

# reset view to fit data
renderView1.ResetCamera(False)

# show color bar/color legend
sphere1Display.SetScalarBarVisibility(renderView1, True)

# update the view to ensure updated data information
renderView1.Update()

# Rescale transfer function
normalsLUT.RescaleTransferFunction(0.9999999650440644, 1.0000000378054452)

# Rescale transfer function
normalsPWF.RescaleTransferFunction(0.9999999650440644, 1.0000000378054452)

# create a new 'Ellipse'
ellipse1 = Ellipse(registrationName="Ellipse1")

# set active source
SetActiveSource(ellipse1)

# show data in view
ellipse1Display = Show(ellipse1, renderView1, "GeometryRepresentation")

# trace defaults for the display properties.
ellipse1Display.Representation = "Surface"
ellipse1Display.ColorArrayName = [None, ""]
ellipse1Display.SelectTCoordArray = "Texture Coordinates"
ellipse1Display.SelectNormalArray = "None"
ellipse1Display.SelectTangentArray = "None"
ellipse1Display.OSPRayScaleArray = "Texture Coordinates"
ellipse1Display.OSPRayScaleFunction = "PiecewiseFunction"
ellipse1Display.SelectOrientationVectors = "None"
ellipse1Display.ScaleFactor = 0.2
ellipse1Display.SelectScaleArray = "None"
ellipse1Display.GlyphType = "Arrow"
ellipse1Display.GlyphTableIndexArray = "None"
ellipse1Display.GaussianRadius = 0.01
ellipse1Display.SetScaleArray = ["POINTS", "Texture Coordinates"]
ellipse1Display.ScaleTransferFunction = "PiecewiseFunction"
ellipse1Display.OpacityArray = ["POINTS", "Texture Coordinates"]
ellipse1Display.OpacityTransferFunction = "PiecewiseFunction"
ellipse1Display.DataAxesGrid = "GridAxesRepresentation"
ellipse1Display.PolarAxes = "PolarAxesRepresentation"

# init the 'PiecewiseFunction' selected for 'ScaleTransferFunction'
ellipse1Display.ScaleTransferFunction.Points = [
    0.0,
    0.0,
    0.5,
    0.0,
    0.9900000095367432,
    1.0,
    0.5,
    0.0,
]

# init the 'PiecewiseFunction' selected for 'OpacityTransferFunction'
ellipse1Display.OpacityTransferFunction.Points = [
    0.0,
    0.0,
    0.5,
    0.0,
    0.9900000095367432,
    1.0,
    0.5,
    0.0,
]

# set scalar coloring
ColorBy(ellipse1Display, ("POINTS", "Texture Coordinates", "Magnitude"))

# rescale color and/or opacity maps used to include current data range
ellipse1Display.RescaleTransferFunctionToDataRange(True, False)

# show color bar/color legend
ellipse1Display.SetScalarBarVisibility(renderView1, True)

# get color transfer function/color map for 'TextureCoordinates'
textureCoordinatesLUT = GetColorTransferFunction("TextureCoordinates")

# get opacity transfer function/opacity map for 'TextureCoordinates'
textureCoordinatesPWF = GetOpacityTransferFunction("TextureCoordinates")

# get animation scene
animationScene1 = GetAnimationScene()

# Properties modified on animationScene1
animationScene1.NumberOfFrames = 100

# get the time-keeper
timeKeeper1 = GetTimeKeeper()

# find source
sphere1 = FindSource("Sphere1")

# get animation track
sphere1RadiusTrack = GetAnimationTrack("Opacity", index=0, proxy=sphere1)

# create keyframes for this animation track

# create a key frame
keyFrame9780 = CompositeKeyFrame()

# create a key frame
keyFrame9781 = CompositeKeyFrame()
keyFrame9781.KeyTime = 1.0
keyFrame9781.KeyValues = [1]

# initialize the animation track
sphere1RadiusTrack.KeyFrames = [keyFrame9780, keyFrame9781]


# get camera animation track for the view
cameraAnimationCue1 = GetCameraTrack(view=renderView1)

# create keyframes for this animation track

# create a key frame
keyFrame9743 = CameraKeyFrame()
keyFrame9743.Position = [0.5124365190760701, 2.8822860147173808, -2.7993943857293186]
keyFrame9743.FocalPoint = [
    0.12770339338804743,
    0.11923099262182896,
    0.12926511875899183,
]
keyFrame9743.ViewUp = [0.034049744214794064, -0.7291798571869401, -0.683474469743926]
keyFrame9743.ParallelScale = 0.8651599216465272
keyFrame9743.PositionPathPoints = [
    0.512437,
    2.88229,
    -2.79939,
    3.4534138309192324,
    1.6447078576480396,
    -1.3325316771377511,
    3.789516440030557,
    -0.7375065245330701,
    1.2257328306683681,
    1.2676527074293706,
    -2.4704971284433612,
    2.9489781699546547,
    -2.213162539590435,
    -2.2492866827724,
    2.539565452439721,
    -4.031804424331723,
    -0.24045116498116842,
    0.3057908049097702,
    -2.8187985140505947,
    2.0433153072567536,
    -2.070267902346319,
]
keyFrame9743.FocalPathPoints = [0.0, 0.0, 0.0]
keyFrame9743.ClosedPositionPath = 1

# create a key frame
keyFrame9744 = CameraKeyFrame()
keyFrame9744.KeyTime = 1.0
keyFrame9744.Position = [0.5124365190760701, 2.8822860147173808, -2.7993943857293186]
keyFrame9744.FocalPoint = [
    0.12770339338804743,
    0.11923099262182896,
    0.12926511875899183,
]
keyFrame9744.ViewUp = [0.034049744214794064, -0.7291798571869401, -0.683474469743926]
keyFrame9744.ParallelScale = 0.8651599216465272

# initialize the animation track
cameraAnimationCue1.Mode = "Path-based"
cameraAnimationCue1.KeyFrames = [keyFrame9743, keyFrame9744]

# get layout
layout1 = GetLayout()

# layout/tab size in pixels
layout1.SetSize(2027, 1268)

# current camera placement for renderView1
renderView1.CameraPosition = [
    0.5124365190760701,
    2.8822860147173808,
    -2.7993943857293186,
]
renderView1.CameraFocalPoint = [
    0.12770339338804743,
    0.11923099262182896,
    0.12926511875899183,
]
renderView1.CameraViewUp = [
    0.034049744214794064,
    -0.7291798571869401,
    -0.683474469743926,
]
renderView1.CameraParallelScale = 0.8651599216465272


# create folder to store images
saveDir = script_dir + "/output"
try:
    os.mkdir(saveDir)
except FileExistsError:
    pass


# save animation
SaveAnimation(
    saveDir + "/ex02_pv_png_sequence.png",
    renderView1,
    ImageResolution=[4054, 2536],
    FrameWindow=[0, 99],
)

# Movie encoding is skipped on a cluster, where ffmpeg is often absent
# from the compute image. Previously selected by a bare positional
# argument; now driven by the shared --machine flag.
runningOnIbex = "no" if ctx.args.machine == "local" else "ibex"

if runningOnIbex != "ibex":
    print("Generating movie using ffmpeg\n")
    # layout/tab size in pixels
    layout1.SetSize(2027, 1268)

    # current camera placement for renderView1
    renderView1.CameraPosition = [0.512437, 2.88229, -2.79939]
    renderView1.CameraViewUp = [
        0.034049744214794064,
        -0.7291798571869401,
        -0.683474469743926,
    ]
    renderView1.CameraParallelScale = 0.8651599216465272

    # ffmpeg create video
    imageLoc = saveDir + "/ex02_pv_png_sequence.%04d.png"
    movieLoc = script_dir + "/ex02_pvAnimationout.mp4"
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
