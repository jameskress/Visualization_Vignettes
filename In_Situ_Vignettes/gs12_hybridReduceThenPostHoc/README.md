# gs12 Reduce in situ, draw afterwards

Save a small part of the data while the simulation runs, and make the
pictures from it later. Every 100 steps the Gray-Scott miniapp hands its
128 × 128 × 128 grid to ParaView Catalyst, which saves two things: the surface
where the V chemical's concentration is 0.2, and one slice, half a cell from
the middle. When the run is over, `pvbatch` (ParaView without its window) draws
from them. Many production runs work this way.

| The picture planned before the run | One nobody planned |
| :---: | :---: |
| ![The whole surface](Testing/Baseline/gs12_hybridReduceThenPostHoc_same.png) | ![The front half cut away](Testing/Baseline/gs12_hybridReduceThenPostHoc_cutaway.png) |

Both show step 900 and come from the same saved files. Left: the surface,
coloured by the U chemical's concentration from 0.15 (blue) to 0.5 (red).
Right: the front half taken away, in other colours and from another side. The
surface shows U again, from 0.15 (purple) to 0.5 (yellow). The slice fills the
cut ends and shows V rising inside them, from 0.2 (black) to 0.45 (pale
yellow).

## What you will learn

- The way between [gs01](../gs01_firstInSituImage/README.md) (draw in situ,
  keep only pictures) and [gs02](../gs02_postHocVsInSitu/README.md) (save the
  whole grid, draw afterwards), and what each one costs.
- That another picture from the saved data needs one short `pvbatch` run, not
  a new simulation.
- What the saved data can no longer answer, and so what to decide before the
  run.

## Run it

You need a Gray-Scott build with Catalyst and timers on (`ENABLE_CATALYST=ON`,
`ENABLE_TIMERS=ON`; see the [miniapp README](../../Miniapps/gray-scott/README.md)),
and a Python 3 with Pillow for the verdict (set `GS_PYTHON` to one if your
`python3` has none). `pvbatch` comes from the ParaView that build used.

```bash
cd In_Situ_Vignettes/gs12_hybridReduceThenPostHoc
GS_BIN=/path/to/gray-scott ./run_local.sh            # 1, 2 and 4 ranks
GS_BIN=/path/to/gray-scott RANKS=2 ./run_local.sh
```

On the clusters, from this directory:

```bash
GS_BIN=/path/to/gray-scott sbatch gs12_shaheen_runScript.sbat
GS_BIN=/path/to/gray-scott sbatch gs12_ibex_runScript.sbat
```

Each rank count gets `output/runs/catalyst_np<ranks>/` (the saved data and the
pictures drawn from it), `output/runs/insitu_np<ranks>/` (a second run that
draws in situ, to compare with) and a verdict in `output/np<ranks>/`.

**Now change the picture.** Edit a colour map or a camera in `gs12_look.py`
and draw again from the run you have:

```bash
GS_BIN=/path/to/gray-scott python3 -E ../common/gs_vignette.py --vignette-dir . \
    --variant catalyst --ranks 2 --work output/runs/catalyst_np2 --posthoc-look cutaway
```

The next `./run_local.sh` uses your edit too, and its baseline check fails
until you undo it. `--ranks` may be smaller than the run's. Draw one look at a
time in a run directory: of two started at the same moment, or on two nodes,
only one is noted there, and a new run could replace the directory while the
other still draws.
On a cluster, draw inside a job, after loading the build's `MODULES.sh` and
setting `GS_LAUNCHER` as the `.sbat` file does. `-E` lets your Python start
after a ParaView module has pointed `PYTHONPATH` at ParaView's own.

You can also open `gs12_surface_*.vtpd` and `gs12_slice_*.vtpd` in ParaView.

## The files

| File | What it is |
| :--- | :--- |
| `gs12_catalyst.json` | the simulation's settings: 128³ grid, 1000 steps, Catalyst every 100 |
| `gs12_catalyst.py` | in situ: saves the surface and the slice, draws nothing |
| `gs12_posthoc.py` | afterwards: reads them and draws one picture per step, in the look asked for |
| `gs12_look.py` | the surface, the slice and the two looks, `same` and `cutaway`; every script uses it |
| `gs12_insitu.py` | the second run's script: draws `same` in situ, for the verdict |
| `gs12_validate.py` | the verdict (below) |

## What it costs

On the workstation (KW61316, ParaView 6.2.1, 28 Dec 2026), one run of each:

| Ranks | Way | Written during the run, MB | In the simulation's output calls, s | Start to every picture, s | Then another look, s |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 1 | save, then draw | 23.5 | 2.1 | 30.9 | 4.6 |
| 1 | draw in situ | 1.9 | 3.4 | 27.7 | 27.7 |
| 2 | save, then draw | 23.7 | 1.9 | 20.8 | 5.6 |
| 2 | draw in situ | 1.9 | 4.4 | 18.1 | 18.1 |
| 4 | save, then draw | 23.9 | 1.7 | 15.4 | 6.9 |
| 4 | draw in situ | 1.9 | 5.9 | 12.6 | 12.6 |

- *Written during the run* is the saved surface and slice, or the pictures.
  U and V on the whole grid at the same 10 steps are 335.5 MB of numbers
  (8 bytes each), 14 times as much; in the files gs02 writes, 465 MB.
- *In the simulation's output calls* is the time the simulation waited for
  Catalyst (`write_step`, slowest rank, summed over the 10 output steps).
- *Start to every picture* is the simulation's loop plus, for the first way,
  one `pvbatch` run, starting ParaView included.
- *Then another look* is one more `pvbatch` run, or the simulation's loop
  again: in situ, a new picture needs a new run.

The first set of pictures is complete a few seconds later than in situ. The
next one costs a `pvbatch` run instead of a simulation, and that cost depends on
how many steps were saved, not on how long the simulation ran. This run lasts
seconds, so there is little to save, and less on more ranks: they make the
simulation faster but not `pvbatch`. On 16 ranks of a Shaheen node another look
took 5.0 s, against 6.1 s for the simulation again. After a day-long run it is
still a matter of seconds, against a day.

## What to know before you use it

- **Decide what to keep before the run.** The saved surface is v = 0.2 and the
  slice is at z = 6.35 (the grid goes from 0 to 12.8). A surface at another
  value, or a slice elsewhere, needs the simulation again. Other colours,
  cameras and cuts do not.
- **A surface is not always small.** Its size follows the pattern, not the
  grid: 0.09 MB at step 0 and 3.7 MB at step 900, and still growing. On a 64³
  grid run for 5000 steps and saved every 500, the pattern fills the box: the
  surface and slice took 40 MB, and U and V on the whole grid are 42 MB of
  numbers. The slice is 1.0 MB at every step.
- **Save each cell once.** Each rank also holds copies of its neighbours' cells
  (ghost cells), which the surface needs to have no gaps between ranks.
  `RemoveGhostInformation` drops the copies before saving. Without it, cells at
  rank boundaries are saved twice, and no picture shows that.
- **`options` is a fixed name.** Catalyst looks for a variable called `options`
  in its script. Under another name its settings are ignored, with only a
  warning in `simulation.log`, and the files go to a directory called
  `datasets/`.

## How it is checked

`gs12_validate.py` judges the runs of one rank count and writes one results
JSON, as every other vignette does. It fails when:

- a simulation exited non-zero, or the output was not on exactly steps 0,
  100, ..., 900;
- gray-scott was built from other source than this checkout's
  ([the build check](../README.md#the-gray-scott-in-situ-vignettes-gsnn));
- a step has no saved surface or slice, or the final one is empty;
- a slice does not hold as many squares as the plane has grid cells
  (128 × 128), or the surface or slice has a different number of cells than on
  the first rank count (the first one where no launch was refused), at
  any step;
- `pvbatch` failed, a picture is missing, or two steps have the same picture;
- at any step, the picture drawn from the saved surface differs from the one
  drawn in situ (by more than 0.1% of pixels; on the workstation they are
  identical);
- a final picture differs from the first rank count's, or from the baseline in
  `Testing/Baseline/`.

The baselines were blessed on KW61316 from the 1-rank run.
