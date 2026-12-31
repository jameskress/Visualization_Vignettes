# gs12_hybridReduceThenPostHoc -- the post hoc half (pvbatch script)
#
# Run after the simulation, as often as you like:
#
#   mpiexec -n 2 pvbatch --force-offscreen-rendering gs12_posthoc.py \
#       --run-dir DIR --look cutaway
#
# It reads the surface and the slice that gs12_catalyst.py saved and draws one
# picture per saved step, in the look asked for (gs12_look.py has them).

import argparse
import glob
import os
import re
import sys

from paraview.simple import OpenDataFile, SaveScreenshot

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gs12_look  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--run-dir", required=True)
parser.add_argument("--look", choices=sorted(gs12_look.LOOKS), default="same")
args, _ = parser.parse_known_args()
run_dir = os.path.abspath(args.run_dir)


def saved(name):
    """{step: file} of the saved surface or slice."""
    found = {}
    for path in glob.glob(
        os.path.join(glob.escape(run_dir), "gs12_" + name + "_*.vtpd")
    ):
        found[int(re.search(r"_(\d+)\.vtpd$", path).group(1))] = path
    return found


surfaces, slices = saved("surface"), saved("slice")
if not surfaces or sorted(surfaces) != sorted(slices):
    raise SystemExit(
        "{0}: surfaces at steps {1}, slices at steps {2}".format(
            run_dir, sorted(surfaces), sorted(slices)
        )
    )
steps = sorted(surfaces)
# ParaView reads a list of files as a time series.
readers = [
    OpenDataFile([files[step] for step in steps]) for files in (surfaces, slices)
]
view = gs12_look.LOOKS[args.look](*readers)

for index, step in enumerate(steps):
    view.ViewTime = readers[0].TimestepValues[index] if len(steps) > 1 else 0.0
    SaveScreenshot(
        os.path.join(run_dir, "gs12_{0}_{1:06d}.png".format(args.look, step)),
        view,
        ImageResolution=gs12_look.IMAGE_SIZE,
    )
