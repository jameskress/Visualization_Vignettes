# gs03_guiToCatalyst -- File > Save Catalyst State, without the GUI
#
# Loads a saved ParaView state and writes the Catalyst script the GUI's
# File > Save Catalyst State would write for it. The GUI's menu item opens
# the "Save Catalyst State Options" dialog and then calls
# paraview.detail.catalyst_export.save_catalyst_state(file, options); this
# script makes the same call with the same options, so a site with no
# display can export too. The launcher runs it before the simulation for
# the `export` variant, so every run checks that this ParaView still turns
# the state into a working script.
#
#   pvbatch --force-offscreen-rendering gs03_export.py \
#       --state gs03_pipeline.pvsm --output gs03_catalyst.py
#
# The state names the sample file its reader opened. The file need not
# exist here: the reader logs "Error opening file" and the export goes on,
# because in situ the reader is replaced by the simulation's data and its
# file is never read.
#
# Author: James Kress, <james@jameskress.com>

import argparse
import os
import sys

from paraview import catalyst
from paraview.detail.catalyst_export import save_catalyst_state
from paraview.simple import GetExtractors, LoadState

parser = argparse.ArgumentParser(
    description="Write the Catalyst script for a saved ParaView state."
)
parser.add_argument("--state", required=True, help="a ParaView state (.pvsm)")
parser.add_argument("--output", required=True, help="the Catalyst script to write")
args = parser.parse_args()

LoadState(args.state)
if not GetExtractors():
    # The exporter itself only warns, and writes a script that runs and
    # draws nothing.
    sys.exit(
        "error: {0} has no extractor, so its Catalyst script would write "
        "nothing. In the GUI: Extractors > Image > PNG.".format(args.state)
    )

# The "Save Catalyst State Options" dialog, field by field.
options = catalyst.Options()
# Extracts Output Directory (default "datasets"): "." writes the images into
# the directory the simulation runs in, as gs01 does.
options.ExtractsOutputDirectory = "."
# Global Trigger: Time Step, so every call from the simulation (every
# plotgap steps) is a chance to extract. The default.
options.GlobalTrigger = "Time Step"
# Enable Catalyst Live: off. A batch job has nobody to connect, and a Live
# connection attempt costs time on every step. The default.
options.EnableCatalystLive = 0

if os.path.exists(args.output):
    os.remove(args.output)
save_catalyst_state(args.output, options)
if not os.path.isfile(args.output):
    sys.exit("error: ParaView wrote no script to {0}".format(args.output))
print("wrote", args.output)
