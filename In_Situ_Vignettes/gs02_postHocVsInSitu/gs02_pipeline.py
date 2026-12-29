# gs02_postHocVsInSitu -- the picture, as one ParaView pipeline
#
# Both halves of gs02 draw with this function: gs02_catalyst.py inside the
# running simulation, gs02_posthoc.py afterwards from the files the
# simulation wrote. Because it is the same ParaView code, the two final
# pictures should be the same picture, and the verdict checks that they
# are. Only where the data comes from differs.
#
# The picture is gs01's: the surface where v = 0.2, coloured by u from 0.15
# to 0.5, from a fixed camera.

from paraview.simple import (
    ColorBy,
    Contour,
    CreateView,
    GetColorTransferFunction,
    GetScalarBar,
    GhostCells,
    Show,
)

IMAGE_SIZE = [1024, 768]


def build(source):
    """Contour `source` and show it in a new render view; returns the view.

    `source` is the simulation's grid: Catalyst's producer in situ, the
    .pvti reader post hoc. Either way each rank holds its block with one
    layer of ghost cells on the low side; GhostCells adds the rest so the
    surface is shaded as on one rank along rank boundaries.
    """
    ghosts = GhostCells(Input=source)
    surface = Contour(Input=ghosts)
    surface.ContourBy = ["POINTS", "v"]
    surface.Isosurfaces = [0.2]
    surface.ComputeScalars = 0

    view = CreateView("RenderView")
    view.ViewSize = IMAGE_SIZE
    view.OrientationAxesVisibility = 0
    view.UseColorPaletteForBackground = 0
    view.Background = [0.0, 0.0, 0.0]
    view.CameraFocalPoint = [3.15, 3.15, 3.15]
    view.CameraPosition = [13.5, 10.5, 15.0]
    view.CameraViewUp = [0.0, 1.0, 0.0]
    view.CameraViewAngle = 30.0

    display = Show(surface, view)
    ColorBy(display, ("POINTS", "u"))
    # After Show and ColorBy, which would otherwise rescale the map.
    lut = GetColorTransferFunction("u")
    lut.ApplyPreset("Cool to Warm", True)
    lut.AutomaticRescaleRangeMode = "Never"
    lut.RescaleTransferFunction(0.15, 0.5)
    display.SetScalarBarVisibility(view, True)
    bar = GetScalarBar(lut, view)
    bar.Title = "u"
    bar.ComponentTitle = ""
    # ParaView 6 takes std::format specs for these.
    bar.AutomaticLabelFormat = 0
    bar.LabelFormat = "{:<#.2f}"
    bar.RangeLabelFormat = "{:<#.2f}"
    return view
