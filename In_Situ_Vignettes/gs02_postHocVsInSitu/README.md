# gs02 Post hoc vs in situ

The same pictures of a running simulation, made two ways:

- **Post hoc.** The Gray-Scott miniapp writes u and v to ParaView image
  files (`.pvti`) every 100 steps. When it has finished, `pvbatch` reads
  them back and draws a picture of each step.
- **In situ.** The miniapp hands u and v to ParaView Catalyst every 100
  steps, and Catalyst draws the picture while the simulation runs. Only the
  pictures are written.

Both draw with the same ParaView code, `gs02_pipeline.py`, so the two
final pictures are the same picture: on the workstation they match pixel
for pixel on 1 and 2 ranks, and on 4 ranks 6 of 786,432 pixels differ.

![Step 900, post hoc and in situ alike](Testing/Baseline/gs02_postHocVsInSitu_catalyst.png)

The surface where the V chemical's concentration is 0.2, coloured by the U
chemical's concentration from 0.15 (blue) to 0.5 (red), at step 900 of a
64 × 64 × 64 run (gs01 draws the same scene).

## What you will learn

- The two ways to get pictures out of a simulation, and what each writes
  to disk.
- That a Catalyst script is an ordinary ParaView script whose input is the
  simulation instead of a file reader: one pipeline serves both ways.
- What each way costs: bytes written, time spent writing them, and the time
  from starting the run to having every picture.

## Run it

You need a Gray-Scott build with Catalyst and timers on (`ENABLE_CATALYST=ON`,
`ENABLE_TIMERS=ON`; see the [miniapp README](../../Miniapps/gray-scott/README.md)).
`pvbatch` is taken from the ParaView that build used, so both ways run the
same ParaView.
The verdict needs Python 3 with Pillow. `run_local.sh` stops before either
run if `python3` has none; set `GS_PYTHON` to a Python that does, e.g.
`GS_PYTHON=/path/to/venv/bin/python3 GS_BIN=... ./run_local.sh`.

```bash
cd In_Situ_Vignettes/gs02_postHocVsInSitu
GS_BIN=/path/to/gray-scott ./run_local.sh            # 1, 2 and 4 ranks
GS_BIN=/path/to/gray-scott RANKS=2 ./run_local.sh
```

On the clusters, from this directory:

```bash
GS_BIN=/path/to/gray-scott sbatch gs02_shaheen_runScript.sbat
GS_BIN=/path/to/gray-scott sbatch gs02_ibex_runScript.sbat
```

Each rank count gets two run directories, `output/runs/pvti_np<ranks>/`
(the files, the post hoc pictures `gs02_posthoc_000900.png` and so on, and
`posthoc.log`) and `output/runs/catalyst_np<ranks>/` (the in situ pictures).
One verdict for both goes to `output/np<ranks>/`, and prints the comparison:

```
                                        post hoc       in situ
written to disk, MB                         58.6           2.1
in the simulation's output calls, s          0.39          2.10
pvbatch afterwards, s                       3.89             -
start to every picture, s                   7.14          4.93
```

## The files

| File | What it is |
| :--- | :--- |
| `gs02_pvti.json`, `gs02_catalyst.json` | the simulation's settings: `output_type` `pvti` (write files) or `catalyst_insitu`, every 100 steps, 1000 steps |
| `gs02_pipeline.py` | the picture, as one function that takes any source: the contour, colour map and camera |
| `gs02_posthoc.py` | post hoc: reads every `.pvti` file as a time series and saves a picture of each step |
| `gs02_catalyst.py` | in situ: the simulation's grid as the source, and a PNG extractor |
| `gs02_validate.py` | the verdict (below) |

## What it costs

On the workstation (KW61316, ParaView 6.2.1, 8 Dec 2026), 10 pictures of a
64³ run:

| Ranks | Way | Written to disk, MB | In the simulation's output calls, s | pvbatch afterwards, s | Start to every picture, s |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 1 | post hoc | 58.6 | 0.39 | 3.9 | 7.1 |
| 1 | in situ | 2.1 | 2.10 | - | 4.9 |
| 2 | post hoc | 59.5 | 0.21 | 4.3 | 6.0 |
| 2 | in situ | 2.1 | 2.48 | - | 4.1 |
| 4 | post hoc | 60.4 | 0.16 | 5.1 | 6.2 |
| 4 | in situ | 2.1 | 3.21 | - | 4.1 |

- *Written to disk* is what each way has to write to get its pictures: post
  hoc, the `.pvti` files and their pieces (the pictures pvbatch then draws
  are the same size as the in situ ones, and are not counted); in situ, the
  pictures. Each piece holds the cells its rank owns plus the plane of
  points it shares with the next rank, so more ranks write only a little
  more.
- *In the simulation's output calls* is the time the simulation spent in
  its output calls (`write_step`, slowest rank, summed over the 10 output
  steps): writing files post hoc, drawing in situ.
- *pvbatch afterwards* is the whole post hoc step, starting ParaView
  included.
- *Start to every picture* is the simulation's loop plus, post hoc, pvbatch.

At this size the files are 28 times the size of the pictures, and in situ
has every picture about two seconds sooner, even though drawing makes its
output calls slower than writing. Most of pvbatch's time is starting
ParaView and reading the files back. Both gaps grow with the grid: the
files grow as L³, the pictures stay 1024 × 768.

## How it is checked

`gs02_validate.py` judges both ways' runs of one rank count and writes one
results JSON, as every other vignette does. It fails when:

- the simulation exited non-zero, or the output was not on exactly steps 0,
  100, ..., 900;
- post hoc: a step has no `.pvti` file, or pvbatch failed;
- a picture is missing or blank;
- the in situ and post hoc final pictures differ (by more than 0.1% of
  pixels; on the workstation they are identical);
- a final picture differs from the first rank count's, or from the baseline
  in `Testing/Baseline/`.

The baselines were blessed on KW61316 from the 1-rank run.
