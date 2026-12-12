# gs05_dataReduction -- Catalyst script
#
# Instead of writing u and v on the whole 64 x 64 x 64 grid every 100 steps,
# save only a slice through it: one plane, two fields, as a CSV table of
# points (x, y, z, u, v). Any tool reads that: Python, a spreadsheet,
# ParaView's CSV reader.
#
# It also draws a picture of the slice, so you can see what was kept.

from paraview import catalyst
from paraview.simple import (
    Calculator,
    ColorBy,
    CreateExtractor,
    CreateView,
    GetColorTransferFunction,
    GetScalarBar,
    Show,
    Slice,
    TrivialProducer,
)

producer = TrivialProducer(registrationName="grid")  # Gray-Scott's channel

# Between grid planes (points sit at multiples of 0.1), so no two ranks cut
# the same plane of points. The slice keeps every point of each rank's
# block, halo included, so points on a rank boundary appear once per rank
# that holds them; they carry the same values, and readers drop the copies.
plane = Slice(registrationName="slice_z", Input=producer)
plane.SliceType = "Plane"
plane.SliceType.Origin = [3.2, 3.2, 3.15]
plane.SliceType.Normal = [0.0, 0.0, 1.0]
plane.Triangulatetheslice = 0

# A CSV of point data holds only the arrays, not where the points are. A
# Calculator copies each point's coordinates into an array, "xyz", which
# the CSV writes as the columns xyz:0, xyz:1, xyz:2.
located = Calculator(registrationName="located", Input=plane)
located.Function = "coords"
located.ResultArrayName = "xyz"
csv = CreateExtractor("CSV", located, registrationName="csv")
csv.Trigger = "TimeStep"
csv.Writer.FileName = "gs05_slice_{timestep:06d}.csv"
csv.Writer.FieldAssociation = "Point Data"
csv.Writer.AddMetaData = 0
csv.Writer.Precision = 17  # every digit of a double, so nothing is lost

view = CreateView("RenderView")
view.ViewSize = [1024, 768]
view.OrientationAxesVisibility = 0
view.UseColorPaletteForBackground = 0
view.Background = [0.0, 0.0, 0.0]
view.CameraFocalPoint = [3.15, 3.15, 3.15]
view.CameraPosition = [3.15, 3.15, 17.0]
view.CameraViewUp = [0.0, 1.0, 0.0]
view.CameraViewAngle = 30.0
display = Show(plane, view)
ColorBy(display, ("POINTS", "v"))
lut = GetColorTransferFunction("v")
lut.ApplyPreset("Cool to Warm", True)
lut.AutomaticRescaleRangeMode = "Never"
lut.RescaleTransferFunction(0.0, 0.45)
display.SetScalarBarVisibility(view, True)
bar = GetScalarBar(lut, view)
bar.Title = "v"
bar.ComponentTitle = ""
bar.AutomaticLabelFormat = 0
bar.LabelFormat = "{:<#.2f}"
bar.RangeLabelFormat = "{:<#.2f}"

png = CreateExtractor("PNG", view, registrationName="png")
png.Trigger = "TimeStep"
png.Writer.FileName = "gs05_catalyst_{timestep:06d}.png"
png.Writer.ImageResolution = [1024, 768]

options = catalyst.Options()
options.ExtractsOutputDirectory = "."
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
