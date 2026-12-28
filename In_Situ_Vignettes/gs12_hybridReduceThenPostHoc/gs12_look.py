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
# Beside the middle (6.4) of the 128 x 128 x 128 cells, which are 0.1 wide. The
# slice is there too: halfway between two planes of grid points, so that no two
# ranks cut the same plane of points.
MIDDLE = [6.35, 6.35, 6.35]


def surface(grid):
    """The surface where v = 0.2, with u on it (as in gs01 and gs02).

    Each rank holds its block with ghost cells on the low side only;
    GhostCells adds the rest, so the surface has no gaps between ranks.
    """
    contour = Contour(registrationName="surface", Input=GhostCells(Input=grid))
    contour.ContourBy = ["POINTS", "v"]
    contour.Isosurfaces = [0.2]
    contour.ComputeScalars = 0
    return contour


def cut(grid):
    """The plane z = 6.35, half a cell from the middle of the grid, with u and v."""
    plane = Slice(registrationName="slice", Input=grid)
    plane.SliceType = "Plane"
    plane.SliceType.Origin = MIDDLE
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
    view.CameraFocalPoint = MIDDLE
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
    """The in situ picture: the whole surface, coloured by u."""
    view = _view([17.5, 14.3, 19.2])
    _colour(surface_data, view, "u", "Cool to Warm", 0.15, 0.5, None)
    return view


def draw_cutaway(surface_data, slice_data):
    """A picture nobody planned: the front half of the surface taken away, in
    other colours and from another side. The slice fills the cut ends, where v
    is above the surface's 0.2, and shows how v rises inside."""
    half = Clip(registrationName="behind", Input=surface_data)
    half.ClipType = "Plane"
    half.ClipType.Origin = MIDDLE
    half.ClipType.Normal = [0.0, 0.0, 1.0]
    half.Invert = 1  # keep the half behind the slice
    ends = Clip(registrationName="ends", Input=slice_data)
    ends.ClipType = "Scalar"
    ends.Scalars = ["POINTS", "v"]
    ends.Value = 0.2
    ends.Invert = 0  # keep v > 0.2
    view = _view([1.8, 11.8, 21.4])
    _colour(half, view, "u", "Viridis", 0.15, 0.5, "Lower Right Corner")
    _colour(ends, view, "v", "Inferno", 0.2, 0.45, "Lower Left Corner")
    return view


LOOKS = {"same": draw_same, "cutaway": draw_cutaway}
