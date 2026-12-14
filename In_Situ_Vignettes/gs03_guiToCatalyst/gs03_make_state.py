# gs03_guiToCatalyst -- the GUI steps as a script
#
# The README walks through building gs01's Catalyst picture in the ParaView
# GUI and saving it with File > Save State. This script makes the same
# ParaView calls those GUI steps make, one block per step, so the saved
# state checked in here (gs03_pipeline.pvsm) can be rebuilt and reviewed
# line by line. Building it by hand in the GUI gives an equivalent state.
#
#   pvbatch --force-offscreen-rendering gs03_make_state.py \
#       output/sample/gs-0900.pvti gs03_pipeline.pvsm
#
# The first argument is the sample file `./run_local.sh sample` writes; the
# path is stored in the state as given, so give it relative to this
# directory. In situ the file is never read (see gs03_export.py).
#
# Author: James Kress, <james@jameskress.com>

import os
import sys

from paraview.simple import *  # noqa: F401,F403

if len(sys.argv) != 3:
    sys.exit("usage: gs03_make_state.py SAMPLE.pvti STATE.pvsm")
sample, state = sys.argv[1], sys.argv[2]
if not os.path.isfile(sample):
    # OpenDataFile would return None and the state would be saved without
    # the reader, or not at all.
    sys.exit(
        "error: no sample file {0}; write it with "
        "GS_BIN=/path/to/gray-scott ./run_local.sh sample".format(sample)
    )

# File > Open, the sample .pvti, Apply.
reader = OpenDataFile(sample)

# Pipeline Browser: right-click the reader > Rename, "grid". In situ,
# ParaView replaces a source whose name is a Catalyst channel's with the
# simulation's data; Gray-Scott's channel is "grid".
RenameProxy(reader, "sources", "grid")

# Filters > Alphabetical > Ghost Cells, Apply. One file read on one process
# has no rank boundaries, so the picture looks right without this filter;
# in situ on several ranks the shading changes along every boundary.
ghosts = GhostCells(registrationName="GhostCells1", Input=reader)

# Filters > Contour: Contour By v, Isosurfaces 0.2, Compute Scalars off,
# Apply.
contour = Contour(registrationName="Contour1", Input=ghosts)
contour.ContourBy = ["POINTS", "v"]
contour.Isosurfaces = [0.2]
contour.ComputeScalars = 0

# The render view's Properties (gear icon for the advanced ones): view size
# 1024 x 768 (View > Preview > Custom ...), Orientation Axes off,
# Background: untick "Use Color Palette For Background", Single Color,
# black. Camera: the Adjust Camera button on the view's title bar, then the
# focal point, position, view up and view angle below (gs01's camera).
view = GetActiveViewOrCreate("RenderView")
view.ViewSize = [1024, 768]
view.OrientationAxesVisibility = 0
view.UseColorPaletteForBackground = 0
view.Background = [0.0, 0.0, 0.0]
view.CameraFocalPoint = [3.15, 3.15, 3.15]
view.CameraPosition = [13.5, 10.5, 15.0]
view.CameraViewUp = [0.0, 1.0, 0.0]
view.CameraViewAngle = 30.0

# Show the contour, colour it by u. Color Map Editor: preset "Cool to
# Warm", untick automatic rescaling ("Never"), custom range 0.15 to 0.5,
# show the colour legend.
display = Show(contour, view)
ColorBy(display, ("POINTS", "u"))
lut = GetColorTransferFunction("u")
lut.ApplyPreset("Cool to Warm", True)
lut.AutomaticRescaleRangeMode = "Never"
lut.RescaleTransferFunction(0.15, 0.5)
display.SetScalarBarVisibility(view, True)

# Edit Color Legend Properties: Title "u", Component Title empty, untick
# Automatic Label Format, Label Format and Range Label Format {:<#.2f}.
bar = GetScalarBar(lut, view)
bar.Title = "u"
bar.ComponentTitle = ""
bar.AutomaticLabelFormat = 0
bar.LabelFormat = "{:<#.2f}"
bar.RangeLabelFormat = "{:<#.2f}"

# Extractors > Image > PNG, with the render view active. In its
# properties: File Name gs03_catalyst_{timestep:06d}.png, Image Resolution
# 1024 x 768. Without an extractor the exported script draws nothing.
png = CreateExtractor("PNG", view, registrationName="PNG1")
png.Writer.FileName = "gs03_catalyst_{timestep:06d}.png"
png.Writer.ImageResolution = [1024, 768]

# File > Save State, gs03_pipeline.pvsm.
SaveState(state)
