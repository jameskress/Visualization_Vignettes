# gs09_spotCounting -- Catalyst script
#
# Analysis in situ, with no picture: on every output step, count the spots of
# the Gray-Scott pattern and how big each one is, and append the numbers to
# two small CSV files.
#
#   gs09_spots.csv   step, spots, cells, mean_cells, largest_cells, pieces
#   gs09_sizes.csv   step, cells, spots: how many spots have that many cells
#
# A spot is a connected group of grid cells whose eight corners all have v at
# or above THRESHOLD; cells that share even one corner are connected. Its size
# is its number of cells.
#
# The simulation is split between ranks, and so are the spots. Three things
# make the count right on any number of ranks, in this order:
#
#   1. Threshold keeps the cells inside a spot.
#   2. The halo cells go. Each rank's block has copies of its neighbours'
#      cells on its low side, and at the edge of the grid copies from the
#      opposite side (the grid is periodic). Left in, the copies would be
#      counted twice, and copies at the edge could join two separate spots.
#   3. Connectivity numbers the connected groups. In parallel it matches the
#      points on the ranks' common faces, so the parts of one spot get one
#      number on every rank. The parts still sit on different ranks: their
#      sizes have to be added up over the ranks.

import csv

import numpy as np
from paraview import catalyst
from paraview.simple import (
    Connectivity,
    RemoveGhostInformation,
    Threshold,
    TrivialProducer,
)
from paraview.vtk import vtkCommunicator, vtkMultiProcessController
from vtkmodules.util.numpy_support import numpy_to_vtkIdTypeArray, vtk_to_numpy

THRESHOLD = 0.25
SPOTS_CSV = "gs09_spots.csv"
SIZES_CSV = "gs09_sizes.csv"

producer = TrivialProducer(registrationName="grid")  # Gray-Scott's channel

inside = Threshold(registrationName="inside", Input=producer)
inside.Scalars = ["POINTS", "v"]
inside.ThresholdMethod = "Above Upper Threshold"
inside.UpperThreshold = THRESHOLD
inside.AllScalars = 1  # all eight corners, not any one of them

owned = RemoveGhostInformation(registrationName="owned", Input=inside)

spots = Connectivity(registrationName="spots", Input=owned)
spots.ExtractionMode = "Extract All Regions"
spots.ColorRegions = 1  # the number of each cell's group, as "RegionId"

options = catalyst.Options()
options.GlobalTrigger = "TimeStep"
options.EnableCatalystLive = 0

controller = vtkMultiProcessController.GetGlobalController()


def over_ranks(values, operation):
    """An integer array combined over the ranks, element by element."""
    mine = numpy_to_vtkIdTypeArray(np.ascontiguousarray(values, np.int64), deep=1)
    result = mine.NewInstance()
    result.SetNumberOfTuples(len(values))
    if not controller.AllReduce(mine, result, operation):
        raise RuntimeError("could not combine the spot sizes over the ranks")
    return vtk_to_numpy(result).copy()


def region_ids(data):
    """The group number of each of this rank's cells; empty on a rank that
    holds no part of a spot."""
    found = []
    blocks = data.NewIterator()  # ParaView hands over a set of meshes
    blocks.InitTraversal()
    while not blocks.IsDoneWithTraversal():
        array = blocks.GetCurrentDataObject().GetCellData().GetArray("RegionId")
        if array is not None:
            found.append(vtk_to_numpy(array).astype(np.int64))
        blocks.GoToNextItem()
    return np.concatenate(found) if found else np.zeros(0, np.int64)


def write_rows(path, mode, rows):
    if controller.GetLocalProcessId() == 0:
        with open(path, mode, newline="") as handle:
            csv.writer(handle, lineterminator="\n").writerows(rows)


def catalyst_initialize():
    """Once, before the first step: new files, with their headers."""
    header = ["step", "spots", "cells", "mean_cells", "largest_cells", "pieces"]
    write_rows(SPOTS_CSV, "w", [header])
    write_rows(SIZES_CSV, "w", [["step", "cells", "spots"]])


def catalyst_execute(info):
    # Nothing here draws or writes an extract, so nothing else would run the
    # filters. Every rank must: Connectivity talks to the other ranks. On a
    # rank with no cell inside a spot it prints "No points in data set" and
    # "An error occurred on at least one process". Harmless: the ranks that
    # have cells number the spots among themselves (README, "Traps").
    spots.UpdatePipeline(info.time)
    ids = region_ids(spots.GetClientSideObject().GetOutputDataObject(0))

    # Each rank's cells per group, added up over the ranks: the parts of a
    # spot that crosses a rank boundary become one size.
    highest = over_ranks([ids.max() if len(ids) else -1], vtkCommunicator.MAX_OP)[0]
    sizes = np.bincount(ids, minlength=highest + 1)
    # What adding up per-rank counts would give, to compare with.
    pieces = over_ranks([np.count_nonzero(sizes)], vtkCommunicator.SUM_OP)[0]
    if highest >= 0:
        sizes = over_ranks(sizes, vtkCommunicator.SUM_OP)

    count, cells = len(sizes), int(sizes.sum())
    mean = "{0:.3f}".format(cells / count) if count else ""
    largest = int(sizes.max()) if count else 0
    row = [info.timestep, count, cells, mean, largest, pieces]
    write_rows(SPOTS_CSV, "a", [row])
    size, how_many = np.unique(sizes, return_counts=True)
    rows = [[info.timestep, s, n] for s, n in zip(size, how_many)]
    write_rows(SIZES_CSV, "a", rows)
