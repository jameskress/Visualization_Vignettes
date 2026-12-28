# gs12_hybridReduceThenPostHoc -- the filters and the pictures
#
# Shared by gs12_catalyst.py (saves the reduced data in situ), gs12_posthoc.py
# (draws from it afterwards) and gs12_insitu.py (draws in situ, the picture to
# compare with). Because all three use the same code, a picture drawn from the
# saved surface should be the picture drawn in situ, and the verdict checks it.

from paraview.simple import (
    Clip,
    ColorBy,
    Contour,
    CreateView,
    GetColorTransferFunction,
    GetScalarBar,
    GhostCells,
    RemoveGhostInformation,
    Show,
    Slice,
)

IMAGE_SIZE = [1024, 768]
SLICE_Z = 3.15  # halfway between two planes of grid points


def surface(grid):
    """The surface where v = 0.2, with u on it (gs01's and gs02's surface).

    Each rank holds its block with ghost cells on the low side only;
    GhostCells adds the rest, so the surface has no gaps between ranks.
    """
    contour = Contour(registrationName="surface", Input=GhostCells(Input=grid))
    contour.ContourBy = ["POINTS", "v"]
    contour.Isosurfaces = [0.2]
    contour.ComputeScalars = 0
    return contour


def cut(grid):
    """The plane z = 3.15 through the middle of the grid, with u and v."""
    plane = Slice(registrationName="slice", Input=grid)
    plane.SliceType = "Plane"
    plane.SliceType.Origin = [3.2, 3.2, SLICE_Z]
    plane.SliceType.Normal = [0.0, 0.0, 1.0]
    plane.Triangulatetheslice = 0
    return plane


def owned(data):
    """Without the ghost cells: each piece of the surface is saved once."""
    return RemoveGhostInformation(Input=data)


def _view(position):
    view = CreateView("RenderView")
    view.ViewSize = IMAGE_SIZE
    view.OrientationAxesVisibility = 0
    view.UseColorPaletteForBackground = 0
    view.Background = [0.0, 0.0, 0.0]
    view.CameraFocalPoint = [3.15, 3.15, 3.15]
    view.CameraPosition = position
    view.CameraViewUp = [0.0, 1.0, 0.0]
    view.CameraViewAngle = 30.0
    return view


def _colour(data, view, name, preset, low, high, corner):
    """Show `data` coloured by point array `name` on a fixed range."""
    display = Show(data, view)
    ColorBy(display, ("POINTS", name))
    # After Show and ColorBy, which would otherwise rescale the map.
    lut = GetColorTransferFunction(name)
    lut.ApplyPreset(preset, True)
    lut.AutomaticRescaleRangeMode = "Never"
    lut.RescaleTransferFunction(low, high)
    display.SetScalarBarVisibility(view, True)
    bar = GetScalarBar(lut, view)
    bar.Title = name
    bar.ComponentTitle = ""
    if corner:
        bar.WindowLocation = corner
    # ParaView 6 takes std::format specs for these.
    bar.AutomaticLabelFormat = 0
    bar.LabelFormat = "{:<#.2f}"
    bar.RangeLabelFormat = "{:<#.2f}"


def draw_same(surface_data, slice_data=None):
    """The in situ picture: the whole surface, coloured by u (as gs02's)."""
    view = _view([13.5, 10.5, 15.0])
    _colour(surface_data, view, "u", "Cool to Warm", 0.15, 0.5, None)
    return view


def draw_cutaway(surface_data, slice_data):
    """A picture nobody planned: the front half of the surface taken away, in
    other colours and from another side. The slice fills the cut ends, where v
    is above the surface's 0.2, and shows how v rises inside."""
    half = Clip(registrationName="behind", Input=surface_data)
    half.ClipType = "Plane"
    half.ClipType.Origin = [3.2, 3.2, SLICE_Z]
    half.ClipType.Normal = [0.0, 0.0, 1.0]
    half.Invert = 1  # keep z < SLICE_Z
    ends = Clip(registrationName="ends", Input=slice_data)
    ends.ClipType = "Scalar"
    ends.Scalars = ["POINTS", "v"]
    ends.Value = 0.2
    ends.Invert = 0  # keep v > 0.2
    view = _view([-0.7, 8.0, 15.5])
    _colour(half, view, "u", "Viridis", 0.15, 0.5, "Lower Right Corner")
    _colour(ends, view, "v", "Inferno", 0.2, 0.45, "Lower Left Corner")
    return view


LOOKS = {"same": draw_same, "cutaway": draw_cutaway}
