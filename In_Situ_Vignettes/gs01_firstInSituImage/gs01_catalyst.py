# gs01_firstInSituImage -- Catalyst script
#
# ParaView Catalyst runs this script inside the simulation. The top of the
# file runs once, when the simulation starts Catalyst, and builds an
# ordinary ParaView pipeline. Each time the simulation hands over data
# (every `plotgap` steps, 100 in gs01_catalyst.json) Catalyst updates the
# pipeline and the extractor at the bottom writes one PNG.
#
# The picture: the surface where v = 0.2, coloured by u, from the same
# camera as gs01_actions.yaml, so the Ascent and Catalyst pictures can be
# put side by side.
#
# You can make a script like this in the ParaView GUI (gs03 shows how).
# This one is written by hand and kept short so each line can be read.

from paraview import catalyst
from paraview.simple import *  # noqa: F401,F403

# The simulation's data. The name must match the channel the simulation
# publishes ("grid" in Gray-Scott's Catalyst adaptor).
producer = TrivialProducer(registrationName="grid")

# Gray-Scott marks one layer of ghost cells on the low side of each rank's
# block. A surface filter needs ghosts on every side, or the surface is
# shaded wrongly at rank boundaries (normals from one side only);
# GhostCells makes the missing ones. (A volume
# rendering of the producer must NOT get this filter: the extra layer shows
# as cracks. Miniapps/gray-scott/docs/in-situ-backends.md has both rules.)
ghosts = GhostCells(registrationName="ghosts", Input=producer)
surface = Contour(registrationName="contour_v", Input=ghosts)
surface.ContourBy = ["POINTS", "v"]
surface.Isosurfaces = [0.2]
surface.ComputeScalars = 0

view = CreateView("RenderView")
view.ViewSize = [1024, 768]
view.OrientationAxesVisibility = 0
view.UseColorPaletteForBackground = 0
view.Background = [0.0, 0.0, 0.0]
view.CameraFocalPoint = [3.15, 3.15, 3.15]
view.CameraPosition = [13.5, 10.5, 15.0]
view.CameraViewUp = [0.0, 1.0, 0.0]
view.CameraViewAngle = 30.0

display = Show(surface, view)
ColorBy(display, ("POINTS", "u"))
# Set the colour map after Show and ColorBy: the first ColorBy rescales the
# map to the data and would undo a range set earlier. The range is fixed so
# the same colour means the same u in every picture and on every rank count.
lut = GetColorTransferFunction("u")
lut.ApplyPreset("Cool to Warm", True)
lut.AutomaticRescaleRangeMode = "Never"
lut.RescaleTransferFunction(0.15, 0.5)
display.SetScalarBarVisibility(view, True)
bar = GetScalarBar(lut, view)
bar.Title = "u"
bar.ComponentTitle = ""
# Plain two-decimal labels; the default prints the ends as 1.5e-01, 5.0e-01.
# ParaView 6 takes std::format specs here and prints a printf string such as
# "%.2f" as it is, on every tick.
bar.AutomaticLabelFormat = 0
bar.LabelFormat = "{:<#.2f}"
bar.RangeLabelFormat = "{:<#.2f}"

# One PNG per call. {timestep} is the cycle the simulation passed in (0,
# 100, 200, ...), so the names match Ascent's.
png = CreateExtractor("PNG", view, registrationName="png")
png.Trigger = "TimeStep"
png.Writer.FileName = "gs01_catalyst_{timestep:06d}.png"
png.Writer.ImageResolution = [1024, 768]

options = catalyst.Options()
# Write the extracts into the run directory itself, not a "datasets" folder.
options.ExtractsOutputDirectory = "."
options.GlobalTrigger = "TimeStep"
# Catalyst Live (connecting a ParaView GUI to the running simulation) is
# off: a batch job has nobody to connect, and a Live connection attempt
# costs time on every step.
options.EnableCatalystLive = 0
