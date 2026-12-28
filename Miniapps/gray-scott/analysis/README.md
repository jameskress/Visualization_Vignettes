# In-Transit Analysis Reader

This project provides a flexible and extensible **in-transit reader** for simulation data using **ADIOS2** streams. It leverages a backend system to connect with powerful in-situ visualization and analysis libraries like **Ascent** and **ParaView Catalyst**.

<br>

## Key Features

- **In-Transit Processing**: Connects to a running simulation's ADIOS2 data stream (e.g., using the SST engine) for live analysis.

- **Extensible Backend System**: The reader uses a factory pattern (`backend_factory.cpp`) that can be easily extended to support various analysis libraries.

- **Multiple Visualization Backends**: Out-of-the-box support for both Ascent and ParaView Catalyst.

- **Data Handling**: The dataset is decomposed and redistributed evenly among the analysis ranks (`repartition`), in one of two layouts (`read_decomposition` in the settings, or `--decomposition`):
  - `slab` (the reader's default): each rank reads one slab along the slowest dimension.
  - `brick`: the ranks form a 3D grid from `MPI_Dims_create`, with the axes in the simulation's order, so a brick owns a whole number of writer blocks when every reader boundary falls on a writer boundary (for example when `L` divides evenly by both rank counts on each axis; `sites/shaheen/README.md` has examples). At 262144 writers and 2048 readers a slab spans at least 4096 writers and a brick owns 128 (4 x 4 x 8 blocks). The neighbour planes below make a brick request parts of more blocks (5 x 5 x 9 there), with gaps in the fast dimensions, which a slab's requests never have.

  The Shaheen experiment generator uses `brick` for every run but Paper 1's since 16 Nov 2026: with the shared planes exchanged (below) it was faster than `slab` at every size and pipeline measured, for both backends (`sites/shaheen/README.md`, "Reader decomposition").

  Either way each piece also holds its neighbour's first plane on every axis where it is not the last, so the pieces meet. How it gets that plane is `reader_shared_planes` in the settings:
  - `exchange` (default): the piece reads only its owned box from the writers and takes the plane from the neighbouring reader over MPI after `EndStep` (timer `Halo_Exchange`). The axes go one at a time, so edge and corner points arrive through the other neighbours. On a brick the owned box is read through a memory selection, which SST honours only with BP5 marshalling (the default) from ADIOS2 2.9.2; with SST and `MarshalMethod` set to anything else in the reader's XML, or an older ADIOS2, the whole run uses `read` and rank 0 says so.
  - `read`: the piece reads the plane from the writers with its box, as before. On a brick the planes on the two fast axes are strided in the writer blocks; as far as we know, ADIOS2's BP5 marshalling then sends the whole block for one plane.

  `tests/reader_planes` checks every point of every buffer, shared planes included, for slab and brick and both settings (`ctest -L reader`). Both layouts give bitwise the same data (checked with `L` = 65, 3 to 8 readers). A `preserve` mode (each rank keeps whole writer blocks) is not implemented; the reader stops with an error if it is requested.
- **ADIOS2 parameters**: the reader loads the simulation's ADIOS2 XML (`adios_config` in the settings) and declares `<io name="AnalysisInput">`, so engine parameters for the reader go there. With SST at scale that must include `ControlModule=epoll`: with the default `select()`, a reader connected to more than 1023 writers hangs (ADIOS2 #5272). The engine type comes from the settings. `OpenTimeoutSecs` set in the XML wins over the built-in default. Rank 0 prints the parameters in use.

- **MxN Parallelism**: Designed to run in an MxN configuration where M simulation ranks write data and N analysis ranks read and process it. The reader handles the parallel data redistribution.

<br>

## Analysis Backends

The reader supports multiple backends for analysis. The desired backend is typically specified in the settings JSON file but can be overridden with the `--output-type` flag.

### Ascent (`"output_type": "ascent"`)

The default backend, providing a rich feature set for direct visualization and analysis.

- **Data Modes**: `repartition`. Every cell is published with `ascent_ghosts` = 0: the pieces share their boundary planes of points but no cells, as with Catalyst. Ascent's ghost field is per cell only, so the shared points cannot be flagged as Catalyst flags them; renders and cell-based filters are unaffected, but a point-based query (a point count, or a histogram of `u` or `v`) counts the shared planes twice.

- **Configuration**: Controlled by Ascent action files (e.g., `ascent_actions.yaml`).

### ParaView Catalyst (`"output_type": "catalyst_insitu/catalyst_io"`)

Integrates with the ParaView Catalyst library, allowing you to leverage ParaView's extensive visualization capabilities and Python scripting for analysis pipelines.

- **Data Modes**: `repartition`. The shared planes between neighbouring pieces (one axis for slabs, up to three for bricks) are flagged `DUPLICATEPOINT` in `vtkGhostType`, so point-based analysis does not count them twice: a point count below a threshold matched the global count exactly for 1 to 8 readers in both layouts, and over-counted by 27% with the flags ignored. Pin colour ranges in Catalyst scripts: each rank sees only its own piece, so a range taken from the data differs per rank and the image changes with the rank count.

- **Configuration**: Requires a Catalyst Python script to define the analysis pipeline. The path to this script must be specified in the settings JSON file.

### ADIOS2 writer (`"output_type": "adios_writer"`)

Writes every staged step back to disk with ADIOS2, so an in transit run saves data from the staging nodes and the simulation only pays for the hand-off.

- **Data Modes**: Repartition only. Each rank writes the piece it owns; the shared planes the reader adds are not written (a memory selection picks the owned box out of the buffer), so the file holds the global `u` and `v` arrays once, as the simulation's own BP5 output does. An `AnalysisOutput` of SST with `MarshalMethod=FFS`, or any SST with ADIOS2 older than 2.9.2, ignores memory selections; a slab's owned points are a prefix of its buffer, so it still writes the right values, but a brick's are not, and the reader refuses that combination at startup. Packing the owned box into a contiguous buffer did not fix it: with ADIOS2 2.11 an 8-reader brick read back wrong through FFS even then, and bitwise identical through BP5 marshalling.
- **Output**: `<output_file_name>.bp` from the settings file, or `staged_output.bp`.
- **Configuration**: the `AnalysisOutput` IO of `adios2.xml` in the working directory, if that file exists; otherwise BP5 with ADIOS2's defaults. At scale, one aggregator per staging node (`NumAggregators`) is a good start.
- **Timers**: `ADIOS_Write_Time` as well as the read timers and `total_step`.
- **Write errors**: a failed write (a full disk or quota) prints `[analysis-reader rank R] Fatal error: ADIOS2 write of step N to <file> failed ...` with ADIOS2's message and errno, then aborts the job (#199). Before, BP5's aggregators threw alone, the backend's destructor entered the collective `Close()`, and the job ended in `PMPI_Gather: Message truncated` (MPICH) or hung, with no word of the cause. `tests/reader_write_error` (`ctest -R gs_reader_write_error`, label `reader`) checks it with a simulated failure on the aggregator ranks (`GS_READER_TEST_FAIL_WRITE`, a test hook; never set it in a run). With ADIOS2 2.9.1 and 2.11.0 a real failed write on an aggregator can also hang inside ADIOS2's own `EndStep` before anything is thrown (seen with a subfile on `/dev/full`), and then nothing is printed at all.

All backends end the ADIOS2 step as soon as the step's data is read, before rendering or writing, so the simulation can carry on with its next steps while the reader works. The reads are deferred: both fields of a step arrive together at `EndStep()`, one round of communication with the writers instead of one per field, as ADIOS2 recommends for SST. `ADIOS_EndStep` times that transfer; `ADIOS_Read_U` and `ADIOS_Read_V` now time only the scheduling of the reads. `ADIOS_Wait` is `BeginStep`, which includes waiting for the simulation's next output. `Step_Latency` is the time from the simulation's rank 0 entering `EndStep` (the `gs_endstep_wall` value it writes) to this reader's `BeginStep` returning: the step's delivery. With `adios_endstep_barrier` on the simulation it no longer includes the writers' arrival skew, but it still includes any time the step waited in the queue and any time this reader was still busy with the previous step before calling `BeginStep`; it is the engine's own delivery time only when the reader is idle and waiting. It compares wall clocks on different nodes, so it is good to the nodes' clock agreement (well under the 0.1 s scale it is for).

Stepping: a step that is not ready yet (the `timeout` wait mode, when the simulation is slower than the timeout) is waited for again; only the end of the stream ends the reader, and an ADIOS2 error (`OtherError`) stops it with an error (#42).

Errors: every error stops the job with `MPI_Abort` after each failing rank prints its own `Fatal error` line, from inside the backend's step loop, so nothing is destroyed first. The destructors skip their collectives (`Close()`, `catalyst_finalize`) while an exception is in flight (`analysis/fatal_error.h`, #199).

<br>

## Command-Line Arguments

The reader's behavior is controlled by several command-line arguments:

| Flag (Short/Long) | Description |
|---|---|
| `-f`, `--file` | **Required.** The name of the ADIOS2 file or stream (e.g., `gs.bp`). |
| `-s`, `--settings` | **Required.** Path to the simulation's JSON settings file. |
| `-o`, `--output-type` | Analysis backend: `ascent`, `catalyst_insitu`, `catalyst_io` or `adios_writer`. Overrides the value in the settings file. |
| `-c`, `--mpi-split-color` | Color for `MPI_Comm_split` in MPMD mode. Crucial for in-transit runs. |
| `-e`, `--engine` | Override the ADIOS2 engine (e.g., `SST`, `BP4`, `BP5`). |
| `-b`, `--block-mode` | Data handling: `repartition` (the default and the only mode implemented). |
| `-D`, `--decomposition` | How `repartition` splits the domain: `slab` (default) or `brick`. Overrides `read_decomposition` in the settings file. |
| `-w`, `--sst-wait-mode` | SST wait mode: `block` (default) or `timeout`. |
| `-t`, `--sst-timeout` | Timeout in seconds when `sst-wait-mode` is `timeout`. |
| `-V`, `--adios-verbose` | Set ADIOS2 engine verbose level (`0-5`). |
| `-d`, `--debug` | Enable Conduit blueprint verification (Ascent) or extra logging (Catalyst). |
| `-h`, `--help` | Print the help message. |

<br>

## Running the Reader

### Mode 1: Standalone (Post-Hoc)

In this mode, the reader analyzes a `.bp` file that has already been written to disk. The `settings.json` file should specify the desired `output_type`.

**Example (Ascent):**
```
# Run the analysis reader on 4 cores to process a saved file with Ascent
mpirun -n 4 ./analysis-reader \
    --file gs-adios.bp \
    --settings ../configs/miniapp-settings/settings-ascent.json
```

**Example (Catalyst):**
```
# Run the analysis reader on 4 cores to process a saved file with Catalyst
# Note the required block-mode and that the settings file must point to a catalyst script.
mpirun -n 4 ./analysis-reader \
    --file gs-adios.bp \
    --settings ../configs/miniapp-settings/settings-catalyst-insitu.json \
    --block-mode repartition
```

### Mode 2: Coupled (In-Transit)

This is the **true in-transit mode**, where the simulation and analysis codes run simultaneously, streaming data without writing it to disk. This is typically done using the ADIOS2 `SST` engine.

**1. MPMD (Multiple Program, Multiple Data) Launch**

The simulation and analysis processes are launched in a single `mpirun` command and are assigned different "colors" to partition them into separate communicators.

> [!CAUTION]
> This launch method may be necessary if your system restricts communication between mpi jobs, even mpi jobs in the same job script. If you have problems initializing ADIOS communication this may be the issue.

**Example (16 sim ranks, 4 analysis ranks):**
```
# Make sure the simulation settings file specifies the SST engine.
mpirun -n 16 ./gray-scott --settings-file=./settings-adios-memselect.json \
    : -n 4 ./analysis-reader --file=gs-adios-memselect.bp \
        --settings=settings-ascent.json \
        --engine=SST \
        --block-mode repartition \
        --mpi-split-color=1
```

**2. Separate Launches**

The simulation and analysis codes are launched as separate jobs. They discover each other via the filesystem rendezvous file created by the ADIOS2 SST engine (e.g., `gs.bp.sst`).

**Example (16 sim ranks, 4 analysis ranks):**
```
# Launch simulation in the background
mpirun -n 16 ./gray-scott --settings-file=./settings-adios-memselect.json &

# Launch the reader to connect to the stream
mpirun -n 4 ./analysis-reader --file=gs-adios-memselect.bp \
        --settings=settings-ascent.json \
        --engine=SST \
        --block-mode repartition
```

**ADIOS2 XML Configuration for In-Transit**

For in-transit runs, the simulation code needs an `adios2.xml` configuration file in its run directory to configure the SST engine parameters. A typical configuration for streaming looks like this:

```xml
<adios-config>
    <io name="SimulationOutput">
        <engine type="SST">
            <!-- Set verbosity to 5 for detailed ADIOS2 logs -->
            <parameter key="verbose" value="0"/>
            <!-- SST engine parameters -->
            <parameter key="RendezvousReaderCount" value="0"/>
            <parameter key="QueueLimit" value="5"/>
            <parameter key="QueueFullPolicy" value="Block"/>
            <!-- BP5/SST engine parameters -->
            <parameter key="OpenTimeoutSecs" value="60.0"/>
        </engine>
    </io>
</adios-config>
```

> [!WARNING]
> **SST Engine Limitations:** The ADIOS2 SST engine does **not** support "Span" mode (zero-copy buffer management).
> Ensure that `"adios_span": false` is set in your simulation's JSON settings file when running in-transit.
> Enabling it will cause the simulation to crash with an `Engine SstWriter does not support DoPut` exception.

> [!NOTE]
> In the simulation's settings, `"overwrite_last_step": true` is ignored with SST (the simulation warns and writes every scheduled output step; `metadata.json` records the setting in effect under `backend.overwrite_last_step`). Overwriting closes and reopens the engine at every step, which drops the reader's connection and leaves the reader waiting forever.
>
> In the reader's settings, `"overwrite_last_step": true` makes the `catalyst_io` and `ascent` backends replace their last output instead of writing one per step, as the simulation's writers do. Catalyst gets every step as timestep 0, with the real step as the parameter `real_step`. Ascent's relay extracts are taken out of the actions and the mesh is saved in their place as cycle 0, in the extract's protocol (`common/ascent_overwrite.hpp`). The reader stops (MPI_Abort) if the actions file holds anything besides relay extracts, because Ascent 0.9.6 reloads its actions file on every execute and would run them as written; if a relay extract has parameters other than `path` and `protocol` (such as `fields`); if the options or actions file uses `include`; if the files cannot be read; or if a save fails. `adios_writer` ignores it. The reader prints the setting in effect and records it in `reader_timers/metadata.json` under `options.overwrite_last_step`.

> [!CAUTION]
> If there is a leftover `*.sst` file in your run directory your runs may fail immediately. If your runs are failing unexpectedly, check for this file.

<br>

## Performance Timers and Visualization

This project includes an optional feature to collect and visualize detailed performance timers.

### Enabling Timers

To enable timers, set the `ENABLE_TIMERS` CMake option to `ON`:
```
cmake -DENABLE_TIMERS=ON ..
```

When the reader is built with timers enabled, it writes `reader_timers/steps/rank_NNNNN.jsonl`: one JSON object per step per rank, with the reader's timers (`total_step`, `Blueprint_Time`, `Vis_Time` or `ADIOS_Write_Time`, and the ADIOS2 read timers), memory high-water mark and CPU time.

Inside `Blueprint_Time`, `Read_Setup` times the selection bookkeeping of `ReadRepartition`, `Read_Alloc` the sizing of the field buffers and `Mesh_Build` the mesh handed to the backend (for Catalyst, the Blueprint tree and ghost flags); `ADIOS_EndStep` is in there too. The counters (`c` in each record) are minor page faults per phase: `minflt_alloc`, `minflt_endstep`, and for Ascent `minflt_build` and `minflt_vis`. A field-sized buffer touched for the first time costs one fault per 4 KiB page, time that no timer names. The Ascent, Catalyst and `adios_writer` backends all keep their field buffers across steps (Catalyst its ghost flags too, refilled only when the shape changes), so after the first step nothing field-sized is allocated; on the 64 + 4 node f128 job a fresh pair of 2.2 GB buffers each step cost 1.1 s (`sites/shaheen/README.md`, "In transit reader costs"). Ascent and `adios_writer` record `Read_Setup`, `Read_Alloc` and the fault counters; Catalyst records `Mesh_Build` only. This is the same logger and record format as the simulation; see the [Performance section of the miniapp README](../README.md#performance).

The reader writes `reader_timers/metadata.json` (its run record and start-up marks) but no `summary.json`. `scripts/perf_report.py` still lists the directory, since it has `metadata.json`, but only as a partial row named `reader_timers`. The reader's record has no `schema_version`, so the report warns that it does not understand it; the backend column shows `?` (the reader records its backend as `options.output_type`); and ms/step and the per-timer columns stay empty, because they come from `summary.json`. The report does not read step files. To look at a reader run, load the JSON lines directly, for example with pandas:

```python
import glob, json, pandas as pd
rows = [json.loads(l) for f in glob.glob("reader_timers/steps/*.jsonl") for l in open(f)]
df = pd.json_normalize(rows)          # columns t.total_step, t.Vis_Time, rss_MB, ...
print(df.groupby("step")["t.total_step"].max().describe())
```
