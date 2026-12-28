# gs09_spotCounting -- the recount (pvbatch script)
#
# Counts the spots again, from v saved on the whole grid, to check the count
# made in situ. The launcher runs it after the `pvti` variant, whose
# simulation writes u and v every 500 steps:
#
#   pvbatch --force-offscreen-rendering gs09_posthoc.py --run-dir DIR
#
# It shares nothing with the Catalyst script but the definition of a spot: it
# puts the whole grid together on one process, so no spot is ever split, and
# labels the cells in plain Python, with none of ParaView's filters. The
# sizes go to gs09_recount.json, with what each rank would count alone, added
# up over the ranks (each rank's block is a file of its own):
#   {"threshold": ..., "sizes": {step: [...]}, "pieces": {step: n}}

import argparse
import glob
import json
import os
import re

import numpy as np
from paraview.vtk import vtkMultiProcessController
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkIOXML import vtkXMLImageDataReader, vtkXMLPImageDataReader

THRESHOLD = 0.25  # as in gs09_catalyst.py


def cells_inside(v, threshold):
    """The cells, as a 3D mask, whose eight corners are all at or above it."""
    inside = v >= threshold
    for axis in range(3):
        n = inside.shape[axis]
        low = inside.take(range(n - 1), axis)
        inside = low & inside.take(range(1, n), axis)
    return inside


def spot_sizes(cells):
    """The number of cells in each connected group, largest first. Cells that
    share a corner are connected, so each has up to 26 neighbours."""
    todo = {tuple(c) for c in np.argwhere(cells).tolist()}
    near = (-1, 0, 1)
    sizes = []
    while todo:
        group, size = [todo.pop()], 0
        while group:
            z, y, x = group.pop()
            size += 1
            for cell in [
                (z + a, y + b, x + c) for a in near for b in near for c in near
            ]:
                if cell in todo:
                    todo.remove(cell)
                    group.append(cell)
        sizes.append(size)
    return sorted(sizes, reverse=True)


def read_v(path):
    """v on every point of the grid, from a .pvti file, or on every point of
    one rank's block, from a .vti file."""
    whole = path.endswith(".pvti")
    reader = vtkXMLPImageDataReader() if whole else vtkXMLImageDataReader()
    reader.SetFileName(path)
    reader.Update()
    image = reader.GetOutput()
    v = image.GetPointData().GetArray("v")
    if v is None:
        raise SystemExit("error: no v in {0}".format(path))
    return vtk_to_numpy(v).reshape(image.GetDimensions()[::-1])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    run_dir = parser.parse_args().run_dir
    paths = glob.glob(os.path.join(run_dir, "gs-*.pvti"))
    if not paths:
        raise SystemExit("error: no gs-*.pvti in {0}".format(run_dir))
    sizes, pieces = {}, {}
    for path in sorted(paths):
        step = int(re.search(r"(\d+)\.pvti$", path).group(1))
        sizes[step] = spot_sizes(cells_inside(read_v(path), THRESHOLD))
        blocks = glob.glob(os.path.join(path[: -len(".pvti")], "*.vti"))
        if not blocks:
            raise SystemExit("error: no rank's block beside {0}".format(path))
        pieces[step] = sum(
            len(spot_sizes(cells_inside(read_v(block), THRESHOLD))) for block in blocks
        )
        print("step {0}: {1} spots".format(step, len(sizes[step])))
    with open(os.path.join(run_dir, "gs09_recount.json"), "w") as handle:
        json.dump({"threshold": THRESHOLD, "sizes": sizes, "pieces": pieces}, handle)


# The launcher starts pvbatch on as many ranks as the simulation; one counts.
if __name__ == "__main__":
    if vtkMultiProcessController.GetGlobalController().GetLocalProcessId() == 0:
        main()
