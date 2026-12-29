# gs03 From the ParaView GUI to Catalyst

[gs01](../gs01_firstInSituImage/README.md) draws its Catalyst picture with a
script written by hand. Most people never write one: they build the
picture in the ParaView GUI, on data saved from their simulation, and let
ParaView write the script. This vignette does that for gs01's picture and
runs the exported script inside the Gray-Scott miniapp, unchanged.

The exported script draws gs01's picture: identical pixels on 1 rank, and
on 2 and 4 ranks 1 of 786,432 pixels differs.

![Step 900, drawn by the script the GUI exported](Testing/Baseline/gs03_guiToCatalyst_catalyst.png)

The surface where the V chemical's concentration is 0.2, coloured by the U
chemical's concentration from 0.15 (blue) to 0.5 (red), at step 900 of a
64 × 64 × 64 run, the same scene as gs01 and gs02.

## What you will learn

- How to make a Catalyst script without writing one: build the pipeline in
  the GUI on one saved step, add an *extractor* (what to write, and when),
  and use File > Save Catalyst State.
- Why the file reader must be renamed to the simulation's *channel* name:
  in situ, ParaView replaces the source with that name by the simulation's
  data, so every filter below it runs on the live data instead of the file.
- What one file in the GUI cannot show you: rank boundaries. Without the
  Ghost Cells filter the GUI picture looks right, and the in situ one is
  shaded wrongly in thin lines along the boundaries between ranks.
- That an exported script is an ordinary Python script, and how it differs
  from gs01's hand-written one.

## Run it

You need a Gray-Scott build with Catalyst and timers on (`ENABLE_CATALYST=ON`,
`ENABLE_TIMERS=ON`; see the [miniapp README](../../Miniapps/gray-scott/README.md)),
and for the steps below a ParaView GUI of the same version as the ParaView
that build used. The verdict needs Python 3 with
Pillow (set `GS_PYTHON` if `python3` has none).

```bash
cd In_Situ_Vignettes/gs03_guiToCatalyst
GS_BIN=/path/to/gray-scott ./run_local.sh            # 1, 2 and 4 ranks
GS_BIN=/path/to/gray-scott RANKS=2 ./run_local.sh
```

On the clusters, from this directory:

```bash
GS_BIN=/path/to/gray-scott sbatch gs03_shaheen_runScript.sbat
GS_BIN=/path/to/gray-scott sbatch gs03_ibex_runScript.sbat
```

Each rank count runs two scripts, each in its own run directory:

- `output/runs/catalyst_np<ranks>/`: `gs03_catalyst.py`, the script exported
  from the GUI and checked in here.
- `output/runs/export_np<ranks>/`: a script exported again from the saved
  GUI state (`gs03_pipeline.pvsm`) by this site's ParaView, just before the
  run (`export.log`, `export_launch.json`; about 3 s on the workstation).

One verdict for both goes to `output/np<ranks>/`.

## Make the script yourself

### 1. Save one step of the simulation

```bash
GS_BIN=/path/to/gray-scott ./run_local.sh sample
```

This runs the simulation with `gs03_pvti.json`: gs01's settings, writing a
ParaView image file (`.pvti`) of step 900 only, `output/sample/gs-0900.pvti`.
Use a step where the pattern has formed: the colour map and contour value
are chosen on it.

### 2. Build the picture in the GUI

Open ParaView and do these in order. The names are ParaView 6.2.1's.

| Step | In the GUI |
| :--- | :--- |
| Open the data | File > Open, `output/sample/gs-0900.pvti`, Apply |
| **Name it after the channel** | Pipeline Browser: right-click the reader > Rename, type `grid` |
| **Ghost cells** | with `grid` selected: Filters > Alphabetical > Ghost Cells, Apply |
| The surface | Filters > Contour: Contour By `v`, Isosurfaces `0.2`, untick Compute Scalars, Apply |
| Colour | colour the contour by `u`; Color Map Editor: preset Cool to Warm, Automatic Rescale Range Mode `Never`, custom range 0.15 to 0.5 |
| The legend | Edit Color Legend Properties: Title `u`, untick Automatic Label Format, Label Format and Range Label Format `{:<#.2f}` |
| The view | View > Preview > Custom ..., 1024 × 768; Properties: Orientation Axes off; Background: untick Use Color Palette For Background, Single Color, black |
| The camera | the Adjust Camera button on the view's title bar: focal point (3.15, 3.15, 3.15), position (13.5, 10.5, 15) |
| **What to write** | with the render view active: Extractors > Image > PNG; File Name `gs03_catalyst_{timestep:06d}.png`, Image Resolution 1024 × 768 |
| Keep it | File > Save State, `gs03_pipeline.pvsm` (optional, but you can export from it again later, as this vignette does) |

The three steps in bold are the ones that working on one file in the GUI
never asks for:

- **The name.** Gray-Scott publishes its grid to Catalyst on a channel
  called `grid`. When the exported script creates a source with that name
  inside a running simulation, ParaView gives it the simulation's data
  instead of opening the file, so the file name in the script is never
  used.
- **Ghost cells.** The miniapp splits the grid between ranks and gives each
  rank's block one layer of ghost cells (copies of the neighbour's
  cells), on its low side only. Contour shades the surface with normals
  worked out from the data on both sides of each point. At the high face
  of a block there is nothing beyond it on that rank, so the normals there
  come from one side only and the shading changes along the face. The Ghost
  Cells filter adds the missing layers on every side from the neighbouring
  ranks, and the surface is shaded as on one rank. One file opened in the
  GUI is read as one block, so nothing looks wrong there; see
  [the trap](#the-trap-ghost-cells) below.
- **The extractor.** Without one the script runs and writes nothing.
  `{timestep:06d}` becomes the simulation's step (000000, 000100, ...).

### 3. Export it

File > Save Catalyst State..., `gs03_catalyst.py`. The options dialog:

| Field | Value | Why |
| :--- | :--- | :--- |
| Extracts Output Directory | `.` | the images go where the simulation runs (the default is `datasets`) |
| Global Trigger | Time Step | every time the simulation hands over data, the extractors may run (the default) |
| Enable Catalyst Live | off | a batch job has no GUI to connect to (the default) |

### 4. Run the simulation with it

Set the script in the simulation's settings, as `gs03_catalyst.json` does:
`"output_type": "catalyst_insitu"` and `"catalyst_script_path"` to the
script. `run_local.sh` fills in the path and ParaView's Catalyst library,
always for the scripts this vignette ships. To run your own, call the
launcher it uses (the value after `=` is JSON, so the path is quoted):

```bash
GS_BIN=/path/to/gray-scott python3 ../common/gs_vignette.py --vignette-dir . \
    --variant catalyst --ranks 2 --work output/runs/mine \
    --set "catalyst_script_path=\"$PWD/my_catalyst.py\""
```

The pictures go to `output/runs/mine/`.

### Without a GUI

`gs03_make_state.py` makes the same ParaView calls as the table above, one
block per row, and saved the `gs03_pipeline.pvsm` checked in here. Run it
again and the script exported from the new state is the one checked in; the
state file itself can differ between ParaView 6.2.1 installs, in proxy ids
or in settings the script does not carry. `gs03_export.py`
makes the call File > Save Catalyst State makes,
`paraview.detail.catalyst_export.save_catalyst_state`, with the dialog's
options. Both run in `pvbatch`:

```bash
pvbatch --force-offscreen-rendering gs03_make_state.py output/sample/gs-0900.pvti my.pvsm
pvbatch --force-offscreen-rendering gs03_export.py --state my.pvsm --output my_catalyst.py
```

The export does not need the sample file. When it is missing the reader
logs `Error opening file` and the export carries on: the script only needs
the file's name.

## The exported script next to gs01's

[`gs03_catalyst.py`](gs03_catalyst.py) is checked in exactly as ParaView
wrote it. Compared with gs01's hand-written
[`gs01_catalyst.py`](../gs01_firstInSituImage/gs01_catalyst.py):

| | gs01, by hand | gs03, exported |
| :--- | :--- | :--- |
| The simulation's data | `TrivialProducer(registrationName="grid")` | the file reader, `XMLPartitionedImageDataReader(registrationName='grid', FileName=[...])` |
| Settings left at ParaView's default | written anyway where they matter (camera view up, view angle) | left out |
| Other settings | only the ones the picture needs | also what the GUI set on the way, e.g. the opacity map's range from the sample's data |
| Catalyst options | extracts directory, trigger and Live, each with a comment | only the extracts directory: the others are at their defaults |
| Run after the run | no | yes: from this directory, `pvbatch gs03_catalyst.py` reads the sample file named in it and writes the same picture, as `gs03_catalyst_000000.png` in this directory (the file carries no step number; delete it afterwards) |

Both draw the same picture. The exported script is longer but never needs
editing: change the picture in the GUI and export again.

## The trap: ghost cells

Leave out the Ghost Cells filter and nothing changes in the GUI, or in the
simulation on 1 rank: the picture is gs01's, pixel for pixel. On 4 ranks the
surface is still whole (no pixel turns to background), but its shading
changes in thin lines where it crosses a boundary between two ranks' blocks.
Exported without the filter, on the workstation:

| Ranks | Pixels that differ from gs01's picture (of 786,432) | Verdict |
| ---: | ---: | :--- |
| 1 | 0 | passes |
| 4 | 1,464 (0.19%) | fails: the tolerance is 0.1% |

![A part of step 900 on 4 ranks: with Ghost Cells, without, and the pixels that differ](gs03_seams.png)

A 160 × 120 pixel part of the 4-rank picture, enlarged 3 times: with the
filter (left), without it (middle), and the pixels that differ by more
than 16 of 255 in any colour, in yellow (right). The seams are a pixel or
two wide and easy to miss by eye, which is why the verdict compares every
rank count's picture with the first one's.

## The files

| File | What it is |
| :--- | :--- |
| `gs03_pvti.json` | settings for the sample: gs01's, writing a `.pvti` file of step 900 |
| `gs03_make_state.py` | the GUI steps in step 2 as ParaView calls; writes the state |
| `gs03_pipeline.pvsm` | the saved GUI state, written by `gs03_make_state.py` |
| `gs03_export.py` | File > Save Catalyst State in `pvbatch` |
| `gs03_catalyst.py` | the exported Catalyst script, as ParaView wrote it |
| `gs03_catalyst.json` | the simulation's settings for both runs: gs01's |
| `gs03_validate.py` | the verdict (below) |
| `gs03_seams.png` | the figure above |

## How it is checked

`gs03_validate.py` judges both scripts' runs of one rank count and writes
one results JSON, as every other vignette does. It fails when:

- this site's ParaView could not export a script from `gs03_pipeline.pvsm`;
- the simulation exited non-zero, ran on another rank count than asked for,
  or Catalyst was not called on exactly steps 0, 100, ..., 900;
- gray-scott was built from other source than this checkout's
  ([the build check](../README.md#the-gray-scott-in-situ-vignettes-gsnn));
- a picture is missing or blank;
- the export run was given another script than the one it exported;
- the two scripts' final pictures differ, or either differs from gs01's
  Catalyst baseline, this vignette's baseline in `Testing/Baseline/`, or the
  first rank count's picture (each by more than 0.1% of pixels), or the
  first rank count drew no picture to compare with. The first rank
  count is the first one where neither launch was refused.

gs03's baselines are gs01's picture, so where neither vignette has a
baseline of its own for the machine, the comparisons with gs01's baseline
and with gs03's use the same file. A machine that needs its own gs03
baseline needs one for gs01 too, or the comparison with gs01's fails.

It also notes whether the script exported here is the checked-in one line
for line; on the workstation it is. That is a note and not a failure:
another ParaView version may write the same pipeline differently, and the
pictures decide.

The baselines were made on the workstation from the 1-rank run (ParaView
6.2.1, 14 Dec 2026).
