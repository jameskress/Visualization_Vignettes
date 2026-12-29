# gs09 Count the spots while the simulation runs

The Gray-Scott miniapp simulates two chemicals, U and V, that react and
spread through a box. The pattern starts as one block of V and breaks up into
spots. How many are there, and how big? That question needs no picture. In
this vignette ParaView Catalyst counts and measures the spots inside the
running simulation, every 100 steps, and saves two small tables instead of
the grid. Then the count is checked: the simulation runs again, saves the
whole grid at a few steps, and a separate program counts the spots in those
files.

![Number of spots against the simulation step](gs09_spots.png)

The number of spots in a 64 × 64 × 64 run, counted in situ on 4 ranks every
100 steps (line) and recounted from the saved grid every 500 (circles). It
sometimes falls: spots also join up and fade.

**A spot, here,** is a connected group of grid cells whose eight corners all
have a V concentration of 0.25 or more. Cells that share even one corner are
connected. A spot's size is its number of cells.

**Three words used below.** The simulation runs as several processes, called
**ranks**; the grid is cut into blocks and each rank computes one. So that it
can compute the cells at its block's edge, a rank also keeps copies of its
neighbours' cells next to them: **ghost cells**.

## What you will learn

- How to measure in situ instead of drawing: find the spots with ParaView's
  Threshold and Connectivity filters, and write numbers from a Catalyst
  script.
- Why adding up each rank's count gives the wrong answer, and how to get the
  right one: match the spots between ranks, then add up their parts.
- Why the ghost cells must go before you count.
- How to check an analysis whose input was never saved.

## Run it

You need a Gray-Scott build with Catalyst and timers on (`ENABLE_CATALYST=ON`,
`ENABLE_TIMERS=ON`; see the [miniapp README](../../Miniapps/gray-scott/README.md)).
The ParaView it was built with must have NumPy, which this script counts with.
This prints nothing if it does:

```bash
/path/to/paraview/bin/pvpython -c "import numpy"
```

```bash
cd In_Situ_Vignettes/gs09_spotCounting
GS_BIN=/path/to/gray-scott ./run_local.sh            # 1, 2 and 4 ranks
GS_BIN=/path/to/gray-scott RANKS=2 ./run_local.sh
```

On the clusters, from this directory:

```bash
GS_BIN=/path/to/gray-scott sbatch gs09_shaheen_runScript.sbat
GS_BIN=/path/to/gray-scott sbatch gs09_ibex_runScript.sbat
```

All three rank counts take about 50 seconds on the workstation. Each one
makes two run directories:

- `output/runs/catalyst_np<ranks>/`: the count made in situ, `gs09_spots.csv`
  and `gs09_sizes.csv`.
- `output/runs/pvti_np<ranks>/`: the same simulation saving u and v every 500
  steps (`gs-*.pvti`), and the recount from those files, `gs09_recount.json`.

One verdict for both goes to `output/np<ranks>/`. To draw the figure above
from your own run (needs matplotlib):

```bash
python3 gs09_plot.py --catalyst output/runs/catalyst_np4 --pvti output/runs/pvti_np4
```

## What it saves

`gs09_spots.csv` has one row per output step:

| Column | Meaning |
| :--- | :--- |
| `step` | the simulation step |
| `spots` | how many spots there are |
| `cells` | how many cells they have in all |
| `mean_cells` | cells per spot, on average (empty if there are no spots) |
| `largest_cells` | cells in the largest spot |
| `pieces` | each rank counts the spots in its own cells alone, and the counts are added up: the wrong answer, kept to compare with |

`gs09_sizes.csv` has the whole distribution: `step, cells, spots` says that at
this step so many spots have that many cells.

## What it costs

On the workstation (KW61316, ParaView 6.2.1, 28 Dec 2026), the whole run of
3001 steps, with the count every 100 steps and with no output at all
(`output_type` `none`). Each time is the middle one of three runs:

| Ranks | No output, s | With the count, s | Of that, in Catalyst, s |
| ---: | ---: | ---: | ---: |
| 1 | 9.1 | 10.3 | 1.5 |
| 2 | 4.8 | 6.0 | 1.2 |
| 4 | 2.6 | 3.9 | 1.1 |

- *No output* and *With the count* are the time of the simulation's main loop.
- *In Catalyst* is the time in the 31 output calls (`write_step`, slowest
  rank). Most of it is the first call, which loads ParaView's Python: 0.8 s
  on 4 ranks, and then 10 ms per call. One simulation step takes 0.9 ms
  there.
- About a fifth of each later call is `pieces`, the wrong answer. Leave it
  out (`count_alone` in the script) when you reuse the script.
- The columns do not add up exactly: they come from different runs, and the
  solver's own time varies by a few tenths of a second between runs.
- **Written to disk:** the two tables are 3.9 kB together. Saving U and V at
  the same 31 steps would take about 190 MB (6 MB a step, like the recount's
  files).

## How the script counts

The simulation calls Catalyst on every output step and hands over its block
of the grid, with U and V on it, under the name `grid`. Catalyst loads
[`gs09_catalyst.py`](gs09_catalyst.py) once, at the first output step, and
calls its `catalyst_execute` at each of them, on every rank. There:

1. **Threshold** keeps the cells inside a spot. *All Scalars* is on, so all
   eight corners must be at or above 0.25, not just one.
2. **Remove Ghost Information** drops the ghost cells (see the traps below).
3. **Connectivity** gives every connected group a number, `RegionId`, that
   is the same on every rank.
4. **NumPy** counts this rank's cells for each number (`numpy.bincount`).
5. **AllReduce** adds those counts up over the ranks. Now each spot has its
   full size on every rank, and rank 0 writes the tables.

Nothing in the script draws or writes a ParaView extract, so nothing would
make the filters run: `UpdatePipeline` in `catalyst_execute` does.

## Traps

**Counting on each rank.** The grid is split between the ranks, and a spot on
a boundary is on two of them or more. A rank that looks only at its own cells
counts its part as a spot, or as two when the part that joins them is on
another rank. At step 3000 of this run:

| Ranks | Spots | Each rank's own count, added up (`pieces`) |
| ---: | ---: | ---: |
| 1 | 1337 | 1337 |
| 2 | 1337 | 1363 |
| 4 | 1337 | 1392 |
| 8 | 1337 | 1421 |
| 16 | 1337 | 1472 |

More ranks mean more boundaries and usually a larger error (not always: here
4 ranks do better at step 3000 than 3, 1392 against 1398). On 1 rank there
is none, so a test on 1 rank does not show it. The average size is wrong too:
the parts of a spot are counted as small spots.

**Ghost cells.** Each rank's block also has copies of its neighbours' cells
on its low side. Left in, they are counted twice. At the edge of the grid the
copies come from the opposite side, because the grid is periodic (what leaves
on one side enters on the other), and there they add spots that are not
there, even on 1 rank. Without step 2 the script finds 1349 spots at step 3000
on 1, 2 and 4 ranks. The total number of cells is wrong as well, and differs
with the number of ranks: 6778, 6860 and 6946, where there are 6730.

**Spots across the edge of the grid.** Because the grid is periodic, a spot
can leave on one side and enter on the other. This script counts its two
parts as two spots. So does the recount, so the check does not show it. If
your question needs them joined, match the groups on opposite faces before
you count.

**A serial filter that is not.** Inside ParaView, making a
`vtkConnectivityFilter` in Python gives the parallel one behind Connectivity.
It talks to the other ranks, so calling it only on the ranks that have a spot
stops the run with an MPI error, or hangs it. That is why the script counts
each rank's own spots (`pieces`) in a few lines of NumPy.

**A ParaView without NumPy.** ParaView can be built without it, and it does
not use your own Python's packages. `run_local.sh` stops at the start if the
build's `pvpython` says so. In a run of your own, the simulation stops at the
first output step with `ModuleNotFoundError: No module named 'numpy'`.
Two older site builds of ParaView 6.2.1 are like that: 2026.11 on Shaheen and
2026.12 on Ibex. 2026.12.3 on Shaheen and 2026.12.4 on Ibex have it. Build
Gray-Scott with one of those: its `gray-scott` and the ParaView loaded at run
time must match. Each site's `build-gs-catalyst.sh <new prefix>` does that
([Shaheen](../../Miniapps/gray-scott/sites/shaheen/README.md), "Vignette
builds"; [Ibex](../../Miniapps/gray-scott/sites/ibex/README.md)).

**Error messages that are not errors.** With many ranks, some hold no part of
a spot in the early steps. ParaView 6.2.1's Connectivity then prints this in
`simulation.log`, when rank 0 is one of them and others have cells (on 12
ranks here, up to step 400):

```text
vtkPConnectivityFilter: No points in data set
vtkPConnectivityFilter: An error occurred on at least one process.
Algorithm vtkPConnectivityFilter returned failure for request
```

The count is right: the ranks that have cells number the spots among
themselves.

## How it is checked

`gs09_validate.py` judges both runs of one rank count and writes one results
JSON, as every other vignette does. It fails when:

- a simulation exited non-zero, ran on another rank count than asked for, or
  its output was not called on exactly the steps in its settings;
- gray-scott was built from other source than this checkout's
  ([the build check](../README.md#the-gray-scott-in-situ-vignettes-gsnn));
- `gs09_spots.csv` does not have exactly one row per output step;
- a step's number of spots, cells, mean or largest does not match its sizes
  in `gs09_sizes.csv`;
- the recount did not run on every saved step or used another threshold, or
  it finds another number of spots, other sizes or other per-rank counts at
  any step that both runs have (every 500);
- any step differs from the first rank count's (the first one where both runs
  could be started: a missing launcher or modules that fail prevent that);
- there are 100 spots or fewer at the last step: the pattern did not form.

The recount ([`gs09_posthoc.py`](gs09_posthoc.py)) shares only the definition
of a spot with the Catalyst script. It reads the whole grid on one process, so
no spot is split, and finds the groups in plain Python with none of ParaView's
filters. For `pieces` it counts again in each rank's own file.

There is no picture to compare, so this vignette has no baseline.

## The files

| File | What it is |
| :--- | :--- |
| `gs09_catalyst.py` | the Catalyst script that counts |
| `gs09_catalyst.json` | the simulation's settings for it: 3001 steps, output every 100 |
| `gs09_pvti.json` | the same simulation saving the grid every 500 steps |
| `gs09_posthoc.py` | the recount from the saved grid, run by `pvbatch` |
| `gs09_validate.py` | the verdict |
| `gs09_plot.py` | draws `gs09_spots.png`, the figure above |
| `run_local.sh`, `gs09_*_runScript.sbat` | run both simulations, the recount and the verdict on each rank count: on one machine, on Shaheen III, on Ibex |
