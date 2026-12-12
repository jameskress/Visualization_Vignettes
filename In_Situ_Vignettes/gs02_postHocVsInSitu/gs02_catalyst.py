# gs02_postHocVsInSitu -- the in situ half (Catalyst script)
#
# Catalyst runs this inside the simulation. The pipeline comes from
# gs02_pipeline.py, which gs02_posthoc.py uses too, so the in situ and the
# post hoc pictures are drawn by the same code. Every time the simulation
# hands over its grid (every 100 steps) the extractor writes one PNG; no
# data file is written.

import os
import sys

from paraview import catalyst
from paraview.simple import CreateExtractor, TrivialProducer

# Catalyst loads this script by path, so its directory is not on the module
# search path; add it to find gs02_pipeline.py.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gs02_pipeline  # noqa: E402

producer = TrivialProducer(registrationName="grid")  # Gray-Scott's channel
view = gs02_pipeline.build(producer)

png = CreateExtractor("PNG", view, registrationName="png")
png.Trigger = "TimeStep"
png.Writer.FileName = "gs02_catalyst_{timestep:06d}.png"
png.Writer.ImageResolution = gs02_pipeline.IMAGE_SIZE

options = catalyst.Options()
options.ExtractsOutputDirectory = "."
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
