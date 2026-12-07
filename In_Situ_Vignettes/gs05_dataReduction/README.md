# gs05 Data reduction

Save less data while the simulation runs. Instead of writing u and v on the
whole 64 × 64 × 64 grid every 100 steps, the Gray-Scott miniapp hands its
grid to an in situ library, which keeps one slice through it, the plane
z = 3.15, and writes that. Ascent and ParaView Catalyst both do it, in their
own file formats, and the saved slices are checked against each other.

| Ascent's picture of the slice | Catalyst's picture of the slice |
| :---: | :---: |
| ![Ascent, step 900](Testing/Baseline/gs05_dataReduction_ascent.png) | ![Catalyst, step 900](Testing/Baseline/gs05_dataReduction_catalyst.png) |

Both show the V chemical's concentration on the slice at step 900, from 0
(blue) to 0.45 (red). The pictures are for looking; the saved data is the
output.

## What you will learn

- How to keep only part of the data, in situ: a slice filter in front of a
  save-data step (Ascent's `relay` extract, Catalyst's CSV extractor).
- How much that saves, and why it is less than you might expect at this
  size.
- How to check reduced data: read it back and make sure it covers the whole
  plane, once, with the same values on every rank count.

## Run it

You need a Gray-Scott build with Ascent, Catalyst and timers on, and a
Python 3 with Pillow and h5py for the verdict.

```bash
cd In_Situ_Vignettes/gs05_dataReduction
GS_BIN=/path/to/gray-scott ./run_local.sh            # 1, 2 and 4 ranks
GS_BIN=/path/to/gray-scott RANKS=2 ./run_local.sh
```

On the clusters, from this directory:

```bash
GS_BIN=/path/to/gray-scott sbatch gs05_shaheen_runScript.sbat
GS_BIN=/path/to/gray-scott sbatch gs05_ibex_runScript.sbat
```

A build with both Ascent and Catalyst needs only `GS_BIN`. Where the two
are separate builds because they cannot share one process, as with the
Shaheen builds on the site ParaView module (#182), set `GS_BIN_ASCENT` and
`GS_BIN_CATALYST` instead ([gs01's README](../gs01_firstInSituImage/README.md)
says why).

Each run gets its own directory, `output/runs/<library>_np<ranks>/`, and
each rank count's verdict goes to `output/np<ranks>/` (one results file for
both libraries, their final pictures, and the costs in
`gs05_dataReduction_insitu_timing.csv`). The saved slices are in the run
directories:

- Ascent: `gs05_slice.cycle_000900.root` and, with more than one rank, a
  directory `gs05_slice.cycle_000900/` with one `domain_NNNNNN.hdf5` per
  rank. Open the `.root` file in VisIt, or read the HDF5 files with h5py:
  each holds a Conduit Blueprint mesh (`mesh/coordsets/coords/values/x`,
  `mesh/fields/v/values`, ...).
- Catalyst: `gs05_slice_000900.csv`, one row per point: `u, v, xyz:0,
  xyz:1, xyz:2`. Python's `csv` module, pandas, a spreadsheet or ParaView's
  CSV reader opens it.

## The files

| File | What it is |
| :--- | :--- |
| `gs05_ascent.json`, `gs05_catalyst.json` | the simulation's settings: library, every 100 steps, 1000 steps |
| `gs05_actions.yaml` | Ascent: a `slice` pipeline, a `relay` extract that saves it as Blueprint HDF5, and a picture of it |
| `gs05_catalyst.py` | Catalyst: a `Slice` filter, a Calculator that copies each point's position into an array (a CSV holds arrays, not positions), a CSV extractor and a PNG extractor |
| `gs05_validate.py` | the verdict (below) |

Things worth knowing:

- **Cut between grid planes.** The grid's points sit at multiples of 0.1, so
  the slice is at z = 3.15, not 3.2. A slice exactly on a plane of points
  can be cut by two ranks at once and saved twice with different areas
  (the miniapp's `docs/in-situ-backends.md` describes the case).
- **Each rank saves its block's halo too.** A point on a rank boundary is in
  two ranks' blocks, so it appears twice in the saved data, with the same
  values. Readers must drop the copies; the verdict checks they agree.
- **Ascent's slice plane is single precision.** Its saved z is 3.150000047;
  Catalyst's is 3.15.

## What it saves

On the workstation (KW61316, ParaView 6.2.1 and Ascent 0.9.6, 6 Dec 2026).
A full write is u and v, 8 bytes each, at all 64³ points: 4,194 kB per
step.

| Library | Ranks | Saved per step, kB | Full write ÷ saved | Library call, ms each | First call, s |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Ascent | 1 | 364 | 11.5 | 167 | 0.21 |
| Ascent | 2 | 381 | 11.0 | 134 | 0.16 |
| Ascent | 4 | 405 | 10.4 | 117 | 0.14 |
| Catalyst | 1 | 402 | 10.4 | 64 | 1.6 |
| Catalyst | 2 | 410 | 10.2 | 71 | 1.8 |
| Catalyst | 4 | 417 | 10.1 | 101 | 2.8 |

- *Saved per step* is every file the library wrote for one step's slice.
  More ranks save a little more, because each rank saves its own halo.
- *Library call* is the whole call on a saving step (`write_step`, slowest
  rank), averaged over the steps after the first; it includes drawing the
  picture. *First call* includes building the pipeline (and for Catalyst,
  starting ParaView's Python).

The slice holds 1/64 of the grid's points, yet the files are about a tenth
of a full write, not a sixty-fourth. The field values are a small part of
them: Ascent writes every point's x, y and z and the triangles explicitly,
and the CSV stores each number as text with every digit. The saving grows
with the grid: a slice has L² points and the grid L³, so at L = 512 the same
kind of slice is roughly 100 times smaller than a full write (about 84
bytes per saved point against 16 per grid point). Writing only the
fields, or a coarser slice, saves more.

## How it is checked

`gs05_validate.py` reads both libraries' saved slices back and writes one
results JSON, as every other vignette does; each check is named after the
library it is about. It fails when:

- the simulation exited non-zero, or the library was not called on exactly
  steps 0, 100, ..., 900;
- a step has no saved slice;
- the final slice misses any of the plane's 64 × 64 grid points, holds two
  different values for one point, has a point off the grid or a value that
  is not a number, or is not at z = 3.15;
- its values differ from the first rank count's (`--reference-run`), or
  Ascent's from Catalyst's on the same rank count, by more than the
  library's tolerance: 1e-12 for Catalyst, 1e-7 for Ascent. Ascent places
  the slice in single precision from each rank's block, so where ranks
  split the grid in z (8 ranks) two ranks put it about 1e-7 apart in z and
  their values differ by up to 7e-10 on KW61316. Catalyst's are identical
  across rank counts, and Ascent's agree with them to 1e-16 when z is not
  split;
- a picture is missing or blank, or the final picture differs from the
  first rank count's or from the baseline in `Testing/Baseline/` by more
  than 0.1% of pixels.

The baselines were blessed on KW61316 from the 1-rank run.
