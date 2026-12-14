# script-version: 2.0
# Catalyst state generated using paraview version 6.2.1
import paraview
paraview.compatibility.major = 6
paraview.compatibility.minor = 2

#### import the simple module from the paraview
from paraview.simple import *
#### disable automatic camera reset on 'Show'
paraview.simple._DisableFirstRenderCameraReset()

# ----------------------------------------------------------------
# setup views used in the visualization
# ----------------------------------------------------------------

# Create a new 'Render View'
renderView1 = CreateView('RenderView')
renderView1.Set(
    ViewSize=[1024, 768],
    AxesGrid='Grid Axes 3D Actor',
    OrientationAxesVisibility=0,
    CameraPosition=[13.5, 10.5, 15.0],
    CameraFocalPoint=[3.15, 3.15, 3.15],
    UseColorPaletteForBackground=0,
    Background=[0.0, 0.0, 0.0],
)

# ----------------------------------------------------------------
# setup the data processing pipelines
# ----------------------------------------------------------------

# create a new 'XML Partitioned Image Data Reader'
grid = XMLPartitionedImageDataReader(registrationName='grid', FileName=['output/sample/gs-0900.pvti'])
grid.PointArrayStatus = ['u', 'v']

# create a new 'Ghost Cells'
ghostCells1 = GhostCells(registrationName='GhostCells1', Input=grid)

# create a new 'Contour'
contour1 = Contour(registrationName='Contour1', Input=ghostCells1)
contour1.Set(
    ContourBy=['POINTS', 'v'],
    ComputeScalars=0,
    Isosurfaces=[0.2],
    PointMergeMethod='Uniform Binning',
)

# ----------------------------------------------------------------
# setup the visualization in view 'renderView1'
# ----------------------------------------------------------------

# show data from contour1
contour1Display = Show(contour1, renderView1, 'GeometryRepresentation')

# get color transfer function/color map for 'u'
uLUT = GetColorTransferFunction('u')
uLUT.Set(
    AutomaticRescaleRangeMode='Never',
    RGBPoints=GenerateRGBPoints(
        preset_name='Cool to Warm',
        range_min=0.15,
        range_max=0.5,
    ),
    ColorSpace='Diverging',
    NanColor=[1.0, 1.0, 0.0],
    ScalarRangeInitialized=1.0,
)

# trace defaults for the display properties.
contour1Display.Set(
    Representation='Surface',
    ColorArrayName=['POINTS', 'u'],
    LookupTable=uLUT,
    SelectNormalArray='Normals',
    DataAxesGrid='Grid Axes Representation',
    PolarAxes='Polar Axes Representation',
)

# init the 'Piecewise Function' selected for 'ScaleTransferFunction'
contour1Display.ScaleTransferFunction.Points = [-0.9995470643043518, 0.0, 0.5, 0.0, 0.9995477199554443, 1.0, 0.5, 0.0]

# init the 'Piecewise Function' selected for 'OpacityTransferFunction'
contour1Display.OpacityTransferFunction.Points = [-0.9995470643043518, 0.0, 0.5, 0.0, 0.9995477199554443, 1.0, 0.5, 0.0]

# setup the color legend parameters for each legend in this view

# get color legend/bar for uLUT in view renderView1
uLUTColorBar = GetScalarBar(uLUT, renderView1)
uLUTColorBar.Set(
    Title='u',
    ComponentTitle='',
    AutomaticLabelFormat=0,
    LabelFormat='{:<#.2f}',
    RangeLabelFormat='{:<#.2f}',
)

# set color bar visibility
uLUTColorBar.Visibility = 1

# show color legend
contour1Display.SetScalarBarVisibility(renderView1, True)

# ----------------------------------------------------------------
# setup color maps and opacity maps used in the visualization
# note: the Get..() functions create a new object, if needed
# ----------------------------------------------------------------

# get opacity transfer function/opacity map for 'u'
uPWF = GetOpacityTransferFunction('u')
uPWF.Set(
    Points=[0.2034757082298682, 0.0, 0.5, 0.0, 0.5415033302931086, 1.0, 0.5, 0.0],
    ScalarRangeInitialized=1,
)

# ----------------------------------------------------------------
# setup extractors
# ----------------------------------------------------------------

# create extractor
pNG1 = CreateExtractor('PNG', renderView1, registrationName='PNG1')
# trace defaults for the extractor.
pNG1.Trigger = 'Time Step'

# init the 'PNG' selected for 'Writer'
pNG1.Writer.Set(
    FileName='gs03_catalyst_{timestep:06d}.png',
    ImageResolution=[1024, 768],
    Format='PNG',
)

# ----------------------------------------------------------------
# setup camera links
# ----------------------------------------------------------------

# ------------------------------------------------------------------------------
# Catalyst options
from paraview import catalyst
options = catalyst.Options()
options.ExtractsOutputDirectory = '.'

# ------------------------------------------------------------------------------
if __name__ == '__main__':
    from paraview.simple import SaveExtractsUsingCatalystOptions
    # Code for non in-situ environments; if executing in post-processing
    # i.e. non-Catalyst mode, let's generate extracts using Catalyst options
    SaveExtractsUsingCatalystOptions(options)
