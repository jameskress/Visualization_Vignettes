# gs12_hybridReduceThenPostHoc -- the in situ half (Catalyst script)
#
# Catalyst runs this inside the simulation. It draws nothing: every time the
# simulation hands over its grid (every 100 steps) it saves two small parts of
# it, the surface where v = 0.2 and one slice, as ParaView files.
# gs12_posthoc.py makes the pictures from them, after the run.

import os
import sys

from paraview import catalyst
from paraview.simple import CreateExtractor, TrivialProducer

# Catalyst loads this script by path, so its directory is not on the module
# search path; add it to find gs12_look.py.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gs12_look  # noqa: E402

producer = TrivialProducer(registrationName="grid")  # Gray-Scott's channel

for name, data in (
    ("surface", gs12_look.surface(producer)),
    ("slice", gs12_look.cut(producer)),
):
    # VTPD: a small index file, and a directory with one file per rank.
    vtpd = CreateExtractor("VTPD", gs12_look.owned(data), registrationName=name)
    vtpd.Trigger = "TimeStep"
    vtpd.Writer.FileName = "gs12_" + name + "_{timestep:06d}.vtpd"

options = catalyst.Options()
options.ExtractsOutputDirectory = "."
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0
