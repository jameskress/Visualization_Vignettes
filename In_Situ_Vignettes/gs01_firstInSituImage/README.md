# gs01 First in situ image

A simulation that makes its own pictures while it runs. The Gray-Scott
miniapp (`Miniapps/gray-scott`) hands its grid to an in situ library every
100 steps, and the library draws one picture each time. No data file is
written: the picture is the output.

The same picture is made two ways, with **Ascent** and with **ParaView
Catalyst**, so you can compare them.

| Ascent | ParaView Catalyst |
| :---: | :---: |
| ![Ascent, step 900](Testing/Baseline/gs01_firstInSituImage_ascent.png) | ![Catalyst, step 900](Testing/Baseline/gs01_firstInSituImage_catalyst.png) |

Both show step 900 of a 64 × 64 × 64 run: the surface where the V chemical's
concentration is 0.2, coloured by the U chemical's concentration from 0.15
(blue) to 0.5 (red). Ascent also draws the domain's bounding box and axes.

## What you will learn

- How an in situ run is put together: a **settings file** tells the
  simulation which library to use and how often to call it, and an
  **actions file** tells the library what to draw.
- How to write the same picture for Ascent (YAML actions) and for Catalyst
  (a ParaView Python script).
- What in situ costs, read from the simulation's own performance log: time
  computing, time drawing, and the one-off cost of the first picture.

## Run it

You need a Gray-Scott build with Ascent, Catalyst and timers on
(`ENABLE_ASCENT=ON`, `ENABLE_CATALYST=ON`, `ENABLE_TIMERS=ON`; see the
[miniapp README](../../Miniapps/gray-scott/README.md)), and Python 3 with
Pillow for the verdict. `run_local.sh` uses `python3`; set `GS_PYTHON` to
another interpreter if that one has no Pillow.

```bash
cd In_Situ_Vignettes/gs01_firstInSituImage
GS_BIN=/path/to/gray-scott ./run_local.sh                      # Ascent and Catalyst, 1, 2 and 4 ranks
GS_BIN=/path/to/gray-scott VARIANTS=catalyst RANKS=2 ./run_local.sh
```

On the clusters, from this directory:

```bash
GS_BIN_ASCENT=/path/to/gray-scott-ascent GS_BIN_CATALYST=/path/to/gray-scott-catalyst \
    sbatch gs01_shaheen_runScript.sbat     # or gs01_ibex_runScript.sbat
```

Both clusters need one build per library: the site ParaView's Viskores and
the one Ascent brings clash, so Ascent and Catalyst cannot share one
process there. `GS_BIN_ASCENT` and `GS_BIN_CATALYST` name the two builds
(they win over `GS_BIN`, which is enough where one build has both, as on a
workstation). Each launch runs in the environment of its own build: the
`MODULES.sh` beside that binary, or `GS_MODULES_ASCENT` /
`GS_MODULES_CATALYST`. The site script checks both before it starts.

Each run gets its own directory, `output/runs/<variant>_np<ranks>/`, holding
the settings file used, one PNG per picture (`gs01_ascent_000900.png`
and so on), the simulation's log and its performance record under `perf/`.
The verdict for each rank count goes to `output/np<ranks>/`: one results
file for both libraries, `gs01_firstInSituImage_results.json`, the final
pictures as `gs01_firstInSituImage_<variant>.png`, and the costs in
`gs01_firstInSituImage_insitu_timing.csv`.

## The files

| File | What it is |
| :--- | :--- |
| `gs01_ascent.json`, `gs01_catalyst.json` | the simulation's settings. `output_type` picks the library, `plotgap` (100) how often it is called, `steps` (1000) how long the run is. |
| `gs01_actions.yaml` | Ascent's actions: a pipeline (one contour filter) and a scene (what to draw from it, the colour range, the camera). The launcher copies it to `ascent_actions.yaml`, the name Ascent looks for. |
| `gs01_catalyst.py` | the Catalyst script: the same contour and camera as a ParaView pipeline, and a PNG extractor that writes one image per call. |
| `gs01_validate.py` | the verdict (below). |
| `run_local.sh`, `gs01_*_runScript.sbat` | run the simulation, then the verdict, on each rank count. |

Things that are easy to get wrong, and how these files handle them:

- **Fix the colour range.** Both libraries rescale to each step's data by
  default, so the same colour means a different value in every picture.
  The actions and script set u from 0.15 to 0.5.
- **Surfaces need ghost cells on every side** (Catalyst). Gray-Scott marks
  one layer of ghost cells on the low side of each rank's block. A contour
  computed from that is shaded wrongly along rank boundaries, in lines a
  pixel or two wide, so the script adds ParaView's `GhostCells` filter first
  ([gs03](../gs03_guiToCatalyst/README.md#the-trap-ghost-cells) shows it).
  A volume rendering must not get it.
  Ascent needs no such step.
- **One OpenMP thread per rank, unless you plan otherwise.** Ascent and
  ParaView start one thread per core they can see, on every rank. On a
  64-core workstation, 4 ranks of Ascent took 13.4 s per picture that way and
  about 0.1 s with `OMP_NUM_THREADS=1`. `run_local.sh` sets 1 unless you set
  it yourself.
- **Catalyst must load the ParaView the simulation was built against.**
  `catalyst_lib_path` is that ParaView's `lib/catalyst`; the launcher reads
  it from the build's `CMakeCache.txt` (or `CATALYST_LIB`).
- **Turn Catalyst Live off in batch jobs.** Live lets a ParaView GUI connect
  to the running simulation; in a batch job there is nobody to connect.

## What it costs

On the workstation (KW61316, one node, 64 cores, ParaView 6.2.1 and Ascent
0.9.6, 6 Dec 2026). Each step's time is the slowest rank's.

| Library | Ranks | Simulation, ms per step | Picture, ms each | First picture, s |
| :--- | ---: | ---: | ---: | ---: |
| Ascent | 1 | 2.8 | 153 | 0.09 |
| Ascent | 2 | 1.5 | 137 | 0.10 |
| Ascent | 4 | 0.8 | 111 | 0.10 |
| Catalyst | 1 | 2.8 | 63 | 1.5 |
| Catalyst | 2 | 1.5 | 69 | 1.9 |
| Catalyst | 4 | 0.9 | 80 | 2.5 |

- *Simulation* is the solver alone (`compute_step`: halo exchange and
  stencil), averaged over all 1000 steps.
- *Picture* is the whole library call on a drawing step (`write_step`),
  averaged over the drawing steps after the first.
- *First picture* is the first call alone. It includes building the
  pipeline, and for Catalyst starting ParaView's Python, so it is reported
  apart.

At this size one picture costs as much as 20 to 140 simulation steps, and
the simulation draws every 100 steps. The usual lesson of in situ follows:
choose `plotgap` (how often you draw) by what the picture costs against what
a step costs. Larger grids change the ratio; gs02 compares this with writing
files and drawing afterwards.

## How it is checked

`gs01_validate.py` reads both libraries' run directories for one rank
count and writes one results JSON, as every other vignette does; each
check is named after the library it is about. It fails when:

- the simulation exited non-zero, or ran on a different rank count;
- the library was not called on exactly steps 0, 100, ..., 900;
- there is not one picture per call, or any picture is blank;
- the final picture differs from the first rank count's final picture
  (`--reference-run`) by more than 0.1% of pixels. A seam, crack or missing
  block at a rank boundary shows up here;
- the final picture differs from the blessed baseline in
  `Testing/Baseline/` by more than 0.1% of pixels.

The baselines were blessed on KW61316 from the 1-rank run. The 2- and
4-rank pictures differ from them in 1 to 8 pixels out of 786,432.
