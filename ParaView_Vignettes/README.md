# ParaView Vignettes

<!-- The KSL user docs (docs.hpc.kaust.edu.sa) include this file from master
at every build. Use no in-page (#...) or relative links here: write
full GitHub URLs into this repository's master branch instead.
CI checks it: Testing/ksl_docs_check.py. -->

ParaView is an open-source, parallel analysis and visualization application for scientific data. It runs from its GUI, from Python (`pvpython`), or headless in parallel batch jobs (`pvbatch`), and scales from a laptop to thousands of cores.

This folder serves two purposes for High Performance Computing (HPC) visualization:
1.  **The Vignettes:** A collection of self-contained examples demonstrating how to run ParaView scripts in batch mode on HPC resources.
2.  **Interactive Guide:** Documentation on configuring local ParaView clients to connect to remote KAUST HPC clusters (Ibex and Shaheen III).

<br>

## Table of Contents

This page has four parts and an appendix (the page outline links to each):

* **Part 1: Running the Vignettes** (batch processing): the vignettes, generic or local setup, KAUST Ibex setup, KAUST Shaheen III setup
* **Part 2: Interactive ParaView** (client-server mode): client installation and prerequisites, connection setup, KAUST connection guide (GUI options)
* **Part 3: HPC Resource Strategy** (performance cheat sheet)
* **Part 4: Special Use Cases**: custom Python environments, running Jupyter notebooks, recording a Python trace
* **Appendix** (example details and reference)

<br>

---

## Part 1: Running the Vignettes

Use this section if you want to run the provided example scripts (`ex01`, `ex02`, etc.) on a cluster or on your own computer. These examples are designed to run in **Batch Mode** (non-interactively).

### The vignettes

`ex00` to `ex06` show how to do a thing. `ex07` to `ex12` are verification vignettes: they also check what they produce and fail when it changes. `ex13` to `ex15` are first steps on your own data: reading files, slicing, clipping and probing them, then computing new fields from them. Each VisIt vignette has a ParaView counterpart with the same number.

| Vignette | What it shows |
| :--- | :--- |
| [`ex00_pvQuery`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex00_pvQuery) | Load a dataset and print its mesh and variable information |
| [`ex01_pvScreenshot`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex01_pvScreenshot) | A basic rendering pipeline that saves one image |
| [`ex02_pvAnimation`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex02_pvAnimation) | A camera path animation saved as an image sequence |
| [`ex03_pvIsosurfaceAnimation`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex03_pvIsosurfaceAnimation) | An isosurface animated over time |
| [`ex04_pvStreamlineAnimation`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex04_pvStreamlineAnimation) | Streamlines through a vector field |
| [`ex05_pvMultiTimeStepFile`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex05_pvMultiTimeStepFile) | Time-series data, one image per timestep |
| [`ex06_pvLargeData`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex06_pvLargeData) | A large dataset processed in parallel |
| [`ex07_pvScaling`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex07_pvScaling) | Verification: isosurface timing across node and rank counts |
| [`ex08_pvBackendCheck`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex08_pvBackendCheck) | Verification: the job renders on the hardware it asked for |
| [`ex09_pvMeshTopologies`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex09_pvMeshTopologies) | Verification: one pipeline over four mesh topologies |
| [`ex10_pvColormapFidelity`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex10_pvColormapFidelity) | Verification: built-in, custom, log and categorical colour maps with legends |
| [`ex11_pvStateVerification`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex11_pvStateVerification) | Verification: a saved state file loads and renders headlessly |
| [`ex12_pvExtractRegression`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex12_pvExtractRegression) | Verification: per-timestep numbers in a CSV, compared within a tolerance |
| [`ex13_pvReadYourData`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex13_pvReadYourData) | Read your own raw binary, NumPy and CSV files, and check what was read |
| [`ex14_pvSliceClipProbe`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex14_pvSliceClipProbe) | Slice, clip and plot values along a line |
| [`ex15_pvDerivedFields`](https://github.com/jameskress/Visualization_Vignettes/tree/master/ParaView_Vignettes/ex15_pvDerivedFields) | New fields from old: a calculator, a gradient, vorticity and the Q-criterion |

### Generic / Local Setup
*Use this for your local machine or non-KAUST clusters.*

1.  **Clone the Repository:**
    ```bash
    git clone https://github.com/jameskress/Visualization_Vignettes.git
    cd Visualization_Vignettes/ParaView_Vignettes
    ```
2.  **Environment Setup:**
    ```bash
    # Load ParaView module (system dependent)
    module load paraview
    # Or source the provided environment script
    source ../MODULES.sh
    ```
3.  **Run an Example:**
    There is no template script. Each example folder carries two real ones,
    `<ex>_shaheen_runScript.sbat` and `<ex>_ibex_runScript.sbat`, and the
    `RUN CONFIGURATION` block near the top of either is the only part you
    normally edit. Copy the one closer to your scheduler and adjust it:

    ```bash
    cp ex01_pvScreenshot/ex01_ibex_runScript.sbat ex01_pvScreenshot/ex01_mysite_runScript.sbat
    ```

    On a workstation with no scheduler at all, run the vignette directly and
    skip the submission script:

    ```bash
    pvbatch ex01_pvScreenshot/ex01_pvScreenshot.py --machine local
    ```

    With no ParaView installed, the project's Docker image runs `ex01`,
    `ex02` and `ex10` with one command, or opens the whole repository in
    GitHub Codespaces; see "Run a vignette in two minutes" in the main
    [README](https://github.com/jameskress/Visualization_Vignettes/blob/master/README.md#getting-started).

### KAUST Ibex Setup

1.  **Connect:** `ssh <user>@ilogin.ibex.kaust.edu.sa`
    Ibex submits CPU-only jobs from `ilogin` and jobs that ask for a GPU
    from `glogin` (KSL: [Ibex login nodes](https://docs.hpc.kaust.edu.sa/systems/ibex/login_node.html)). Most vignettes
    render on the CPU; `ex06` and `ex08` ask for a GPU, so submit those from
    `glogin.ibex.kaust.edu.sa`.
2.  **Clone:**
    ```bash
    cd /ibex/scratch/<username>/
    git clone https://github.com/jameskress/Visualization_Vignettes.git
    cd Visualization_Vignettes/ParaView_Vignettes
    ```
3.  **Run:**
    ```bash
    sbatch ex01_pvScreenshot/ex01_ibex_runScript.sbat
    ```
    No `module load` first: the script sources `../MODULES.sh` itself, which
    reads the site's current ParaView version and loads the `-gnu-egl` or
    `-gnu-mesa` variant to match. Loading one by hand beforehand has no
    effect, since `MODULES.sh` unloads it again to read the version number.
4.  **Results:** the job log is `exNN.ibex.<job_number>.out`. View images with
    `display *.png`; copy movies to your own computer to watch them.

### KAUST Shaheen III Setup

1.  **Connect:** `ssh <user>@shaheen.hpc.kaust.edu.sa`
2.  **Clone:**
    ```bash
    cd /scratch/<username>/
    git clone https://github.com/jameskress/Visualization_Vignettes.git
    cd Visualization_Vignettes/ParaView_Vignettes
    ```
3.  **Configure & Run:**
    ```bash
    # You MUST edit the script to add your Project Account (e.g., k01)
    vim ex01_pvScreenshot/ex01_shaheen_runScript.sbat
    # Change: #SBATCH --account=k##

    sbatch ex01_pvScreenshot/ex01_shaheen_runScript.sbat
    ```
4.  **Results:** the job log is `exNN.shaheen.<job_number>.out`. View images
    with `display *.png`; copy movies to your own computer to watch them.

> **GPU rendering on Shaheen III: the `ppn` partition**
> `ppn` holds four GPU nodes (`ppn13` to `ppn16`, one or two NVIDIA L40
> each) and four large-memory nodes with no GPU (`ppn9` to `ppn12`). A job
> lands on a GPU node only if it asks for one:
> `--partition=ppn --gres=gpu:1`. It renders on that GPU only with the
> `-egl` ParaView build; the default `-mesa` build renders on the CPU even
> there. In a vignette's job script, change the `#SBATCH` partition and add
> the `--gres` line, then set `VV_MODULE_VARIANT="egl"` in its
> `RUN CONFIGURATION` block: the script picks the module itself through
> `MODULES.sh`, so loading one by hand beforehand has no effect. In a script
> of your own, `module load paraview/<version>-egl`.
> No extra Unix group is needed (checked December 2026).
>
> ParaView is also installed as a module on the Shaheen III GH200 nodes,
> for script-based visualization (`pvbatch` or `pvpython`). Interactive
> client-server sessions are not possible there.

<br>

---

## Part 2: Interactive ParaView

Use this section if you want to use the ParaView GUI on your laptop to visualize data stored on the supercomputer (Client-Server mode).

### Client Installation & Prerequisites

Before connecting, you must prepare your local machine (laptop/desktop).

1.  **Install ParaView:**
    * Download the client from [ParaView.org](https://www.paraview.org/download/).
    * **Crucial:** Your local client version **MUST** match the version on the HPC system (check `module avail paraview` on the cluster).

2.  **OS-Specific Requirements:**
    * **macOS Users:** You **MUST** install [XQuartz (X11)](https://www.xquartz.org/). ParaView requires X11 to display the authentication window and handle the connection tunnel.
    * **Windows Users:** You need a terminal client to handle authentication.
        * **Pitfall:** the standard Windows Command Prompt or PowerShell often fails to handle the **reverse connection tunnel** ParaView needs (an issue with the native OpenSSH implementation).
        * **Solution:** install and use [PuTTY](https://www.putty.org/), which handles the connection reliably.
    * **Linux:** No additional software is typically required.

### Connection Setup

1.  **Get Server Configs (`.pvsc`):**
    * **Ibex:** Download [ibex_server.pvsc](https://gitlab.kaust.edu.sa/kvl/paraview-configs/-/blob/master/pvsc/ibex/default_servers.pvsc)
    * **Shaheen:** Download [shaheen_server.pvsc](https://gitlab.kaust.edu.sa/kvl/paraview-configs/-/blob/master/pvsc/ksl/default_servers.pvsc)
2.  **Load Configs:**
    * Open ParaView → `File` → `Connect...`
    * Click `Load Servers` → Select the downloaded `.pvsc` file.
3.  **Connect:**
    * Select the server (e.g., `shaheen`) from the list and click `Connect`.

### KAUST Connection Guide (GUI Options)

When you click **Connect**, a dialog will appear asking for job settings. Use this guide to choose the right options.

#### **For Shaheen III**

| Option | Setting | Description |
| :--- | :--- | :--- |
| **Queue Name** | `workq` | **Recommended.** Standard exclusive access node. Uses CPU rendering (Mesa). |
| | `shared` | Good for small jobs or quick checks. |
| | `ppn` | **GPU node** (NVIDIA L40). Use only for heavy volume rendering. Half of `ppn` has no GPU: the job must ask for one (`--gres=gpu:1`, see Part 1). |
| **Tasks Per Node** | `192` | For `workq`. Uses all CPU cores for processing. |
| | `224` | For `ppn` (the smallest GPU node has 224 CPU cores; the others have 256). |
| | `16` | For `shared`. |

#### **For Ibex**

| Option | Setting | Description |
| :--- | :--- | :--- |
| **Node Group** | `cpu` | **Recommended.** Uses software rendering (Mesa). Good for 95% of tasks. |
| | `gpu` | Uses hardware rendering. Only for massive geometry or volume rendering. |
| **Tasks/Rank** | `1` to `4` | **Keep this low.** Setting this high splits the RAM too many times and causes crashes. |

<br>

---

## Part 3: HPC Resource Strategy

Use this cheat sheet to determine the resources you need for your job (Interactive or Batch).

### 1. Rendering Backend: Mesa vs. EGL
* **Mesa (Software Rendering):**
    * **Use for:** Isosurfaces, Slices, Clips, and general analysis.
    * **Why:** It is faster and more stable for geometry-heavy workflows on modern CPUs.
    * **Target:** Shaheen `workq` or Ibex `cpu`.
* **EGL (Hardware/GPU Rendering):**
    * **Use for:** Volume Rendering (Fog/Clouds/Fire) or massive triangle counts (>50M).
    * **Target:** Shaheen `ppn` or Ibex `gpu`.
    * **Note:** on Shaheen `ppn`, ask for `--gres=gpu:1`: half of its nodes have no GPU.

The job scripts choose the backend from the module they load, and
`ex08_pvBackendCheck` confirms that a job which asked for a GPU really
renders on it. The details are in the Appendix ("How the rendering backend
is selected").

### 2. Shaheen Configuration Strategy
*Metric: Tasks = CPU Threads*

| Data Size | Queue | Nodes | Tasks Setting |
| :--- | :--- | :--- | :--- |
| **< 16 GB** | `shared` | 1 | 16 |
| **16 GB - 350 GB** | `workq` | 1 | 192 |
| **> 350 GB** | `workq` | 2+ | 192 |

> **The 192 is a ceiling, not a suggestion.** A `workq` node is a dual AMD EPYC
> 9654 with 192 cores and 384 GB, so `ntasks-per-node x cpus-per-task` must
> come to 192 or less. Ask for more and `sbatch` refuses the job outright, which
> is at least a loud failure. `workq` is allocated exclusively, so a job that
> asks for less than 192 is not saving anything; it is leaving cores idle that
> it already owns.

### 3. Ibex Configuration Strategy
*Metric: Tasks = MPI Ranks*

| Goal | Queue | Tasks Setting | Note |
| :--- | :--- | :--- | :--- |
| **Standard Vis** | `batch` | 4 | Balanced CPU/RAM usage. |
| **High RAM** | `batch` | 1 | Gives 100% of node RAM to a single process. |

> **Ibex nodes are not one size.** CPU nodes run from 40 cores (Skylake and
> Cascade Lake, the bulk of them) to 128 (Rome) and 192 (Turin), so a script
> with no `--constraint` has to fit the smallest. GPU nodes are tighter still:
> Ibex pins two cores per node for the WekaIO filesystem, so a 32-core Skylake
> host with V100 or GTX-1080Ti GPUs allocates 30. Any job using `--gres=gpu`
> should keep `ntasks-per-node x cpus-per-task` at or under 30 unless it also
> pins a larger host, for example `--constraint=a100` for 62.

<br>


---

## Part 4: Special Use Cases

### 1. Custom Python Environments
If you are using a custom ParaView plugin or reader that requires external Python packages (like `numpy` or `scipy`), you cannot use standard pip installations.

To protect your default environment, the KAUST ParaView launch scripts are hardcoded to automatically look for custom packages in a highly specific directory: `/scratch/$USER/pv_python_environment`.

**One-Time Setup:**
Use ParaView's built-in Python to install your required packages directly to this target folder:

```bash
# 1. Create the standardized package directory
mkdir -p /scratch/$USER/pv_python_environment

# 2. Load the ParaView module (Ibex or Shaheen)
module load paraview  # (Or the specific Shaheen module variant you are using)

# 3. Install the required package to the target directory
pvpython -m pip install numpy scipy --target=/scratch/$USER/pv_python_environment
```

### 2. Running Jupyter Notebooks
If you prefer to drive ParaView using Jupyter Notebooks (either locally or rendering remotely on the cluster), we have a dedicated set of vignettes and instructions for setting up that workflow.

[Jupyter Notebooks Guide](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/Special_Use_Cases/Jupyter_Notebooks/README.md)

### 3. Recording a Python Trace
ParaView can turn what you do in the GUI into a Python script. Click
`Tools` → `Start Trace`, build your pipeline as usual, then `Tools` →
`Stop Trace`; ParaView shows the script, ready to save. Run it in batch with
`pvbatch` on Ibex or Shaheen III, using a vignette's job script as the
template.

The appendix (repository layout, the shared command-line interface, the
details of each example, how the rendering backend is selected and the test
harness) is on
[GitHub](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/README.md#appendix).

<!-- ksl-docs: end of the part the KSL user docs include (:end-before:) -->

---

## Appendix

### Repository Structure
```
ex##_name/
├── ex##_name.py                  # The vignette
├── ex##_ibex_runScript.sbat      # Ibex submission script
├── ex##_shaheen_runScript.sbat   # Shaheen III submission script
├── ex##_make_state.py            # Fixture generator, where one is needed
├── output/                       # Rendered images, extracts, timing CSVs
└── Testing/
    ├── Baseline/                 # Blessed images + known_good_value.txt
    ├── ex##_name_results.json    # Structured results from the last run
    └── performance_metrics_*.json
```

### Three ParaView behaviours that will otherwise cost you an afternoon

**1. `pvbatch` segfaults on `sys.exit()`.** Whenever a render window has been
created and no usable X display exists, which is every offscreen batch run and
every Slurm compute node, ParaView 6.1 crashes during Python finalization:
the script has already finished and written its results, and the process still
exits 1 with "Segmentation fault". Every rendering vignette here ends with
`vc.exit_vignette()`, which flushes and calls `os._exit()` rather than
unwinding the interpreter. The same script exits 0 under `xvfb-run`, which is
how the cause was pinned down.

**2. `Show()` auto-rescales a lookup table** to the representation's own data
range the first time it colours by an array. Setting a preset and rescaling
*before* the `Show`/`ColorBy` therefore has the rescale silently undone, and
the frame is drawn with a lookup table nobody configured. This cost a 26.5%
whole-frame difference twice, in two unrelated changes. Fetch the transfer
function and rescale it **after** every `Show` and `ColorBy`.

**3. Preset names moved, and the three versions in use fail differently.**
`Viridis (matplotlib)` became `Viridis` in 6.1, not 6.0. Given a name it does
not have, 6.1 raises, 5.13 returns `False`, and **6.0.1 does neither**: it
returns something truthy and leaves the transfer function alone. Use
`vc.apply_color_preset()`, which verifies that the transfer function actually
changed rather than trusting the return value.

### Before the first run on a machine

```bash
export PARAVIEW_PATH=/path/to/paraview/bin      # or module load
python3 ../Testing/prepare_machine.py --check   # non-zero if not ready
python3 ../Testing/prepare_machine.py           # build what is missing
```

`data/topologies/` and `ex11_state.pvsm` are generated per machine and locked
to a ParaView major.minor. A mismatch does not announce itself: an AMR
hierarchy written by 6.1.0 opens under 6.0.1 and quietly reads 216 points
where 842 were written. `test_suite.py` refuses to start on a stale fixture
for that reason. For a machine with no network, see
`Testing/RUNBOOK.md`.

### The shared command-line interface

Every vignette accepts the same flags, so the harness can drive any of them
the same way and you can run any of them by hand the same way. Run any
vignette with `--help` for the full list.

| Flag | Purpose |
| :--- | :--- |
| `--machine {local,ibex,shaheen}` | Execution site. `local` never contacts a scheduler. |
| `--ranks N` / `--nodes N` | How wide to run. |
| `--partition` / `--account` / `--walltime` | Scheduler settings. |
| `--image-width` / `--image-height` | Output resolution. |
| `--data-dir` | Where the static datasets live (also `$VV_DATA_DIR`). |
| `--timesteps N` | Cap how many timesteps to process. |
| `--verbose` | Per-step progress logging. |

Each vignette writes `Testing/<name>_results.json` carrying its metrics,
per-phase timings and assertions, and exits non-zero when an assertion
fails. The submission scripts keep every tunable in one `RUN CONFIGURATION`
block at the top.

> **ex07 onwards need one preparation step.** `ex09` reads the topology
> datasets generated by `data/make_topology_datasets.py`, and `ex11` needs a
> state file generated by its own `ex11_make_state.py`. Both are one-time
> steps; see those vignettes' headers.

### Example Details

**Classic vignettes** -- how to do a thing.

1.  **ex00_pvQuery**: Loading data and querying mesh statistics/metadata.
2.  **ex01_pvScreenshot**: Basic rendering pipeline and saving images.
3.  **ex02_pvAnimation**: Camera path animation.
4.  **ex03_pvIsosurfaceAnimation**: Animating filter parameters (Isovalues).
5.  **ex04_pvStreamlineAnimation**: Flow visualization and particle tracing.
6.  **ex05_pvMultiTimeStepFile**: Handling time-series datasets.
7.  **ex06_pvLargeData**: Optimization for massive datasets (ghost cells, parallel rendering).

**Verification vignettes** -- how to know a thing still works. These assert
on what they produce and fail the suite when it changes.

8.  **ex07_pvScaling**: Isosurface extraction across rank counts, with I/O,
    filter and render time measured separately into a scaling CSV. Asserts
    that geometry is rank-invariant.
9.  **ex08_pvBackendCheck**: Reads the live `GL_VENDOR`/`GL_RENDERER` through
    `GetOpenGLInformation()` and fails when a job that asked for a GPU is
    quietly running on `llvmpipe`. Also fails on a resolution mismatch, the
    other half of the same symptom.
10. **ex09_pvMeshTopologies**: One contour pipeline over four topologies --
    unstructured tetrahedra, overlapping AMR, polydata, and a *deliberately
    ragged* multiblock whose blocks are unequal in every axis.
11. **ex10_pvColormapFidelity**: One field through four transfer functions --
    built-in preset, custom XML map, log-scaled, and categorical -- each with
    an explicitly formatted colour legend.
12. **ex11_pvStateVerification**: Loads a saved `.pvsm` headlessly under
    Xvfb, steps the animation, renders, and disconnects cleanly. Catches a
    state file that no longer loads after a ParaView upgrade.
13. **ex12_pvExtractRegression**: `CreateExtractor`/`SaveExtracts` emitting
    data, image and *numerical* extracts side by side, so the regression
    assertion is a number with a tolerance rather than a pixel diff. The CSV
    is declared with `ctx.add_numeric_extract()`, which routes it into
    `verify.compare_csv`.

**Teaching vignettes** -- how to do a common task with your own data. Each
one is also checked by the suite like the vignettes above.

14. **ex13_pvReadYourData**: Read your own data. The vignette first writes
    three files the way your own code might, then reads each one:
    - `temperature.raw`, float32 with no header at all: `ImageReader` told
      the value type, the byte order, the number of points along each axis,
      the spacing and the origin;
    - `pressure.npy`, a NumPy array: `numpy.load` inside a Programmable
      Source, where each MPI rank memory-maps the file and takes only its own
      slab. NumPy's shape `(nz, ny, nx)` is already VTK's x-fastest order;
    - `particles.csv`, columns `x,y,z,mass`: `CSVReader`, then
      `TableToPoints` told which columns are x, y and z.

    The check is the one to make on your own data: the bounds, point count
    and value range ParaView reports must be the ones you wrote. A wrong
    spacing, axis order or byte order still draws a picture, just the wrong
    one. `data/make_read_your_data.py` shows how the files were written.

    ![Two temperature isosurfaces from the raw file, cut open](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/ex13_pvReadYourData/Testing/Baseline/ex13_pvReadYourData_raw.png?raw=true) ![A slice of the NumPy pressure array](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/ex13_pvReadYourData/Testing/Baseline/ex13_pvReadYourData_npy.png?raw=true) ![The CSV points, coloured by mass](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/ex13_pvReadYourData/Testing/Baseline/ex13_pvReadYourData_csv.png?raw=true)

15. **ex14_pvSliceClipProbe**: Slice, clip and plot over a line, on
    `data/noise.silo`:
    - `Slice` cuts the field with the plane z = 0. Its "Triangulate the
      slice" option is turned off, so the slice keeps the grid's own quads;
    - `Clip` with "Crinkle clip" keeps the whole cells on one side of a
      plane instead of cutting them, so you can see inside the volume;
    - `PlotOverLine` samples the field at evenly spaced points from one
      corner of the grid to the other, and the samples (distance along the
      line, position, value) are saved to a CSV;
    - an `XYChartView` draws the samples as a chart, saved as a PNG.

    The CSV of samples is what the suite compares, sample by sample.

    ![A slice through the noise field at z = 0](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/ex14_pvSliceClipProbe/Testing/Baseline/ex14_pvSliceClipProbe_slice.png?raw=true) ![The noise field with the x > 0 half clipped away](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/ex14_pvSliceClipProbe/Testing/Baseline/ex14_pvSliceClipProbe_clip.png?raw=true)

16. **ex15_pvDerivedFields**: Derived quantities on `data/noise.silo`:
    - the `Calculator` builds a vortex from the point coordinates
      (`coordsX`, `coordsY`, and the unit vectors `iHat`, `jHat`, `kHat`);
    - one pass of the `Gradient` filter gives its gradient, vorticity and
      Q-criterion. Q is positive where rotation outweighs strain, the usual
      definition of a vortex core;
    - the Q-criterion isosurface shows the core as a tube;
    - the vorticity of ex04's `grad` field is checked to be zero, because the
      curl of a gradient always is.

    The vortex comes from a formula, so its vorticity (2 on the axis) and Q
    (1 on the axis) are known exactly, and the vignette checks the computed
    values against them.

    ![A slice coloured by the vortex's vorticity](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/ex15_pvDerivedFields/Testing/Baseline/ex15_pvDerivedFields_vorticity.png?raw=true) ![The Q-criterion isosurface around the vortex core](https://github.com/jameskress/Visualization_Vignettes/blob/master/ParaView_Vignettes/ex15_pvDerivedFields/Testing/Baseline/ex15_pvDerivedFields_qcriterion.png?raw=true)

Every one of these has a VisIt counterpart of the same number in
`VisIt_Vignettes/`. The suites are 1:1 across `ex00` through `ex15`, which
is also what makes `--test_number N` select `exNN` in either suite.

### Batch scripts and the site launchers

The `.sbat` scripts in each vignette directory run the vignette itself,
inside the allocation `sbatch` gives them. They are not a replacement for the
site's interactive launcher and do not overlap with it:

| Path | What it starts | Where the script runs |
| :--- | :--- | :--- |
| `pv_launcher.sh` → `run_pvserver.sbat` | `pvserver`, reverse-connecting to a desktop ParaView client | On the compute nodes; you drive it from the GUI |
| `ex##_<site>_runScript.sbat` | `pvbatch` running one vignette to completion | On the compute nodes, headless |

Two launch details are copied from `run_pvserver.sbat` because they are the
site's proven settings, not preferences:

* **`--map-by ppr:<ranks-per-node>:node`** on the Open MPI path. Without it
  Open MPI packs every rank onto the first node of a multi-node allocation,
  and a scaling study measures one node however many it asked for.
* **`--disable-xdisplay-test`** alongside `--force-offscreen-rendering`. On a
  compute node with no X server the display probe costs a timeout before
  ParaView gives up and renders offscreen anyway.

`ex11` is the one exception to the offscreen flags: it verifies the
on-display path a GUI user takes, so it runs under `Scripts/run_with_display.sh` and forces
nothing.

### How the rendering backend is selected

Loading the right module is only half of it. ParaView 6.0 stopped inferring a
render window from the build alone, and the site's own interactive launcher
-- `run_pvserver.sbat`, the script `pv_launcher.sh` submits for a
reverse-connected GUI session -- picks one explicitly from the module name:

```bash
if [[ "$MODNAME" == *"mesa"* ]]; then
    export VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow
elif [[ "$MODNAME" == *"egl"* ]]; then
    export VTK_DEFAULT_OPENGL_WINDOW=vtkEGLRenderWindow
fi
```

`ParaView_Vignettes/MODULES.sh` now makes the same decision from the same
evidence, so a batch vignette and an interactive session rendering through
the same libraries also render through the same backend. It exports two
things:

| Variable | Meaning |
| :--- | :--- |
| `VV_PARAVIEW_MODULE` | The module that was loaded. `MODULES.sh` does not pin a version: it reads the site's current default and appends the variant, giving `paraview/<site default>-gnu-egl` or `-gnu-mesa` on Ibex and `paraview/<site default>-egl` or `-mesa` on Shaheen. Every run prints the value it resolved, and it is recorded in the metrics. |
| `VTK_DEFAULT_OPENGL_WINDOW` | The render window class ParaView should instantiate. |

An existing `VTK_DEFAULT_OPENGL_WINDOW` in the environment is left alone --
someone who exported it by hand is saying something the script cannot infer.
`Testing/run_tests.py` makes the same decision when it launches `pvbatch`
outside a batch script, reading `$VV_PARAVIEW_MODULE` and falling back to
`$LOADEDMODULES`.

Without the hint an `-egl` module can fall back to `llvmpipe` and still
produce correct-looking images at roughly a hundredth of the speed, with
nothing in the output to say so. `ex08_pvBackendCheck` exists to catch
exactly that, and its `.sbat` scripts derive `--expect-backend` from
`VV_MODULE_VARIANT` so flipping the variant cannot leave a contradictory
expectation behind. ex08 also fails when the environment and the expectation
ask for opposite things -- a Mesa module with `--expect-backend egl` is a
configuration bug that no amount of rendering will reveal, because both
halves succeed on their own terms.

### `pvbatch` vs. `pvpython`
* **`pvpython`**: Serial. Runs on one core. Use for testing on login nodes.
* **`pvbatch`**: Parallel. Runs with MPI. **Always use this for these examples.**
