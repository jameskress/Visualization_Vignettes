# gs12_hybridReduceThenPostHoc -- the picture to compare with (Catalyst script)
#
# A second run of the same simulation draws the picture in situ with this
# script and saves no data, as gs01 and gs02 do. It is not part of the
# workflow gs12 teaches: the verdict needs it to check that the picture drawn
# from the saved surface is the one the simulation would have drawn.

import os
import sys

from paraview import catalyst
from paraview.simple import CreateExtractor, TrivialProducer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gs12_look  # noqa: E402

producer = TrivialProducer(registrationName="grid")  # Gray-Scott's channel
view = gs12_look.draw_same(gs12_look.surface(producer))

png = CreateExtractor("PNG", view, registrationName="png")
png.Trigger = "TimeStep"
png.Writer.FileName = "gs12_insitu_{timestep:06d}.png"
png.Writer.ImageResolution = gs12_look.IMAGE_SIZE

options = catalyst.Options()
options.ExtractsOutputDirectory = "."
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
