# gs02_postHocVsInSitu -- the post hoc half (pvbatch script)
#
# Run after the simulation has written one .pvti file per output step:
#
#   mpiexec -n 2 pvbatch --force-offscreen-rendering gs02_posthoc.py --run-dir DIR
#
# It reads every step back and draws gs02_pipeline.py's picture of each,
# exactly as the Catalyst script does in situ, then writes how long reading
# and drawing took to posthoc_timing.json. The launcher times the whole
# pvbatch run as well, starting ParaView included.

import argparse
import glob
import json
import os
import re
import sys
import time

from paraview.simple import SaveScreenshot, XMLPartitionedImageDataReader

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gs02_pipeline  # noqa: E402

start = time.time()
parser = argparse.ArgumentParser()
parser.add_argument("--run-dir", required=True)
args, _ = parser.parse_known_args()
run_dir = os.path.abspath(args.run_dir)

# One .pvti per output step; ParaView reads a list of files as a time series.
files = sorted(glob.glob(os.path.join(run_dir, "gs-*.pvti")))
if not files:
    raise SystemExit("no gs-*.pvti files in {0}".format(run_dir))
reader = XMLPartitionedImageDataReader(FileName=files)
reader.PointArrayStatus = ["u", "v"]
view = gs02_pipeline.build(reader)

timings = {"files": len(files), "steps": []}
for index, path in enumerate(files):
    # The step number is in the file name (gs-0900.pvti; more digits past
    # step 9999), as the in situ images carry it in theirs.
    step = int(re.match(r"gs-(\d+)\.pvti$", os.path.basename(path)).group(1))
    tick = time.time()
    view.ViewTime = reader.TimestepValues[index] if len(files) > 1 else 0.0
    SaveScreenshot(
        os.path.join(run_dir, "gs02_posthoc_{0:06d}.png".format(step)),
        view,
        ImageResolution=gs02_pipeline.IMAGE_SIZE,
    )
    timings["steps"].append({"step": step, "seconds": time.time() - tick})

timings["script_s"] = time.time() - start
from paraview import servermanager  # noqa: E402

if servermanager.vtkProcessModule.GetProcessModule().GetPartitionId() == 0:
    with open(os.path.join(run_dir, "posthoc_timing.json"), "w") as handle:
        json.dump(timings, handle, indent=2)
