# VisIt Vignettes

<!-- The KSL user docs (docs.hpc.kaust.edu.sa) include this file from master
at every build. Use no in-page (#...) or relative links here: write
full GitHub URLs into this repository's master branch instead.
CI checks it: Testing/ksl_docs_check.py. -->

VisIt is an interactive, parallel analysis and visualization tool for scientific data. It handles scalar and vector fields on 2D and 3D structured and unstructured meshes, and was built to analyze very large datasets on distributed-memory computers, either from its GUI or headless in batch.

This folder serves two purposes for High Performance Computing (HPC) visualization:
1.  **The Vignettes:** A collection of self-contained examples demonstrating how to run VisIt scripts in batch mode on HPC resources.
2.  **Interactive Guide:** Documentation on configuring a local VisIt client to connect to remote KAUST HPC clusters (Ibex and Shaheen III).

<br>

## Table of Contents

This page has three parts and an appendix (the page outline links to each):

* **Part 1: Running the Vignettes** (batch processing): the vignettes, generic or local setup, KAUST Ibex setup, KAUST Shaheen III setup
* **Part 2: Interactive VisIt** (client-server mode): client installation, host profiles, connecting from the GUI
* **Part 3: Writing Your Own Scripts**: recording a Python trace, batch mode, VisIt documentation
* **Appendix** (example details and reference)

<br>

---

## Part 1: Running the Vignettes

Use this section if you want to run the provided example scripts (`ex01`, `ex02`, etc.) on a cluster or on your own computer. These examples are designed to run in **Batch Mode** (non-interactively).

### The vignettes

`ex00` to `ex06` show how to do a thing. `ex07` to `ex12` are verification vignettes: they also check what they produce and fail when it changes. `ex13` to `ex15` are first steps on your own data: reading files, slicing, clipping and probing them, then computing new fields from them. Each ParaView vignette has a VisIt counterpart with the same number.

| Vignette | What it shows |
| :--- | :--- |
| [`ex00_visitQuery`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex00_visitQuery) | Load a dataset and print its mesh and variable information |
| [`ex01_visitScreenshot`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex01_visitScreenshot) | A basic rendering pipeline that saves one image |
| [`ex02_visitAnimation`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex02_visitAnimation) | A camera path animation saved as an image sequence |
| [`ex03_visitIsosurfaceAnimation`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex03_visitIsosurfaceAnimation) | An isosurface animated over time |
| [`ex04_visitStreamlineAnimation`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex04_visitStreamlineAnimation) | Streamlines through a vector field |
| [`ex05_visitMultiTimeStepFile`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex05_visitMultiTimeStepFile) | Time-series data, one image per timestep |
| [`ex06_visitLargeData`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex06_visitLargeData) | A large dataset processed in parallel |
| [`ex07_visitScaling`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex07_visitScaling) | Verification: isosurface timing across node and rank counts |
| [`ex08_visitBackendCheck`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex08_visitBackendCheck) | Verification: the job renders on the hardware it asked for |
| [`ex09_visitMeshTopologies`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex09_visitMeshTopologies) | Verification: one pipeline over four mesh topologies |
| [`ex10_visitColormapFidelity`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex10_visitColormapFidelity) | Verification: built-in, custom, log and categorical colour tables with legends |
| [`ex11_visitStateVerification`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex11_visitStateVerification) | Verification: a saved session restores and renders headlessly |
| [`ex12_visitExtractRegression`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex12_visitExtractRegression) | Verification: per-timestep numbers in a CSV, compared within a tolerance |
| [`ex13_visitReadYourData`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex13_visitReadYourData) | Read your own raw binary, NumPy and CSV files, and check what was read |
| [`ex14_visitSliceClipProbe`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex14_visitSliceClipProbe) | Slice, clip and plot values along a line |
| [`ex15_visitDerivedFields`](https://github.com/jameskress/Visualization_Vignettes/tree/master/VisIt_Vignettes/ex15_visitDerivedFields) | New fields from old: a calculator, a gradient, vorticity and the Q-criterion |

### Generic / Local Setup
*Use this for your local machine or non-KAUST clusters.*

1.  **Clone the Repository:**
    ```bash
    git clone https://github.com/jameskress/Visualization_Vignettes.git
    cd Visualization_Vignettes/VisIt_Vignettes
    ```
2.  **Environment Setup:** on a cluster, `module load visit` (the module name
    may differ); on your own computer, install VisIt from the
    [VisIt website](https://visit-dav.github.io/visit-website/releases-as-tables/#latest).
    `MODULES.sh` is the module setup the job scripts use; adapt it to your
    system's modules.
3.  **Run an Example:**
    On a computer with no scheduler, run the vignette directly:

    ```bash
    visit -cli -nowin -noconfig -s ex01_visitScreenshot/ex01_visitScreenshot.py --machine local
    ```

    Output prints to the terminal. Keep `-noconfig`, and expect exit code 250 whether or not the
    run worked (see "Three VisIt behaviours" in the Appendix).

    To run a script from the VisIt GUI instead, open the VisIt "Command"
    window, paste the following and click "Execute":

    ```python
    import os
    from os.path import join as pjoin
    scripts_dir = "<path to>/Visualization_Vignettes/VisIt_Vignettes"
    Source(pjoin(scripts_dir, "<name of the python script>"))
    ```

    On a cluster with a scheduler: there is no template script. Each example
    folder carries two real ones, `<ex>_shaheen_runScript.sbat` and
    `<ex>_ibex_runScript.sbat`, and the `RUN CONFIGURATION` block near the top
    of either is the only part you normally edit. Copy the one closer to your
    scheduler and adjust it.

    To run the whole suite with all five gates, use `Testing/test_suite.py`
    (see `Testing/README.md`).

### KAUST Ibex Setup

1.  **Connect:** `ssh <username>@ilogin.ibex.kaust.edu.sa`
    Ibex submits CPU-only jobs from `ilogin` and jobs that ask for a GPU
    from `glogin` (KSL: [Ibex login nodes](https://docs.hpc.kaust.edu.sa/systems/ibex/login_node.html)). Only `ex08` asks
    for a GPU; submit it from `glogin.ibex.kaust.edu.sa`.
2.  **Clone:**
    ```bash
    cd /ibex/scratch/<username>
    git clone https://github.com/jameskress/Visualization_Vignettes.git
    cd Visualization_Vignettes/VisIt_Vignettes
    ```
3.  **Run:**
    ```bash
    sbatch ex01_visitScreenshot/ex01_ibex_runScript.sbat
    ```
4.  **Results:** the job log is `exNN.ibex.<job_number>.out`. View images with
    `display *.png`; copy movies to your own computer to watch them.

### KAUST Shaheen III Setup

1.  **Connect:** `ssh <username>@shaheen.hpc.kaust.edu.sa`
2.  **Clone:**
    ```bash
    cd /scratch/<username>
    git clone https://github.com/jameskress/Visualization_Vignettes.git
    cd Visualization_Vignettes/VisIt_Vignettes
    ```
3.  **Configure & Run:**
    ```bash
    # You MUST edit the script to add your Project Account (e.g., k01)
    vim ex01_visitScreenshot/ex01_shaheen_runScript.sbat
    # Change: #SBATCH --account=k##

    sbatch ex01_visitScreenshot/ex01_shaheen_runScript.sbat
    ```
4.  **Results:** the job log is `exNN.shaheen.<job_number>.out`. View images
    with `display *.png`; copy movies to your own computer to watch them.

<br>

---

## Part 2: Interactive VisIt

Use this section if you want to use the VisIt GUI on your laptop to visualize data stored on the supercomputer (client-server mode). The VisIt client runs on your computer, and the VisIt server runs in a batch job on Ibex or Shaheen III, so you can explore very large datasets interactively.

### Client Installation

1.  **Check the version on the cluster:** `module avail visit` on Ibex or
    Shaheen III.
2.  **Install the same version locally** from the
    [VisIt website](https://visit-dav.github.io/visit-website/releases-as-tables/#latest).

**WARNING**: Version matching between client and server is critical. A local VisIt of a different version than the one on Ibex or Shaheen III WILL fail to connect.

### Host Profiles

VisIt is distributed with the KAUST host profiles, so the first time you use VisIt on KAUST resources, load them from the GUI:

1.  Click "Options"
2.  Click "Host profiles and configuration setup"
3.  Select KAUST and click "Install"
4.  Save the settings (Options/Save Settings).

Exit and re-launch VisIt. You should now be able to connect to Ibex and Shaheen III.

**Note:** VisIt 3.4.1 and older do not get the `Shaheen 3` host profile this way. For those versions, create the host profile by hand from the [KAUST Shaheen 3 VisIt Host Profile](https://github.com/visit-dav/visit/blob/develop/src/resources/hosts/kaust/host_kaust_shaheen.xml) in the VisIt repository.

**Other HPC systems:** a host profile for a Slurm cluster looks like this:

```xml
<?xml version="1.0"?>
<Object name="VIEWER">
   <Field name="HOST_PROFILES" type="stringVector">
      "my_hpc_system", "SLURM_SBATCH", "localhost",
      "parallel", "SLURM", "", "/path/to/visit/install"
   </Field>
</Object>
```

The vignettes' `ex*_shaheen_runScript.sbat` and `ex*_ibex_runScript.sbat` scripts show the resources each example asks for.

### Connecting from the GUI

-  Open VisIt on your local computer.
-  Go to: "File→Open file" or click the "Open" button on the GUI.
-  Click the "Host" dropdown menu on the "File open" window that popped up and choose "Ibex" or "Shaheen 3".
-  This will prompt you for your password, unless you have passwordless ssh set up.
-  Navigate to the appropriate file.
-  Once you choose a file, you will be prompted for the number of nodes and processors you would like to use.
-  Once specified, the server side of VisIt will be launched, and you can interact with your data after the job starts.

<br>

---

## Part 3: Writing Your Own Scripts

### Recording a Python Trace
One of the most convenient tools available in the GUI is the ability to convert (or "trace") interactive actions in VisIt to Python code. Users that repeat a sequence of actions in VisIt to visualize their data may find the Trace tool useful. The Trace tool creates a Python script that reflects most actions taken in VisIt, which then can be used in batch mode to accomplish the same actions on Ibex or Shaheen III.

To start tracing from the GUI, click on ``Controls/Command``. An options window will pop up, at the top there will be a ``Record`` button. Hit ``Record`` to start the trace, any time you modify properties, create filters, open files, etc., your actions will be translated into Python syntax. Once you are finished tracing the actions you want to script, click ``Stop``. A Python script should then be displayed to you and can be saved.

### Batch Mode
Run a script with `visit -cli -nowin -s <script.py>`. The vignettes' job scripts show how to submit one as a Slurm job on Ibex and Shaheen III: copy the closest one and change its `RUN CONFIGURATION` block.

### VisIt Documentation
[VisIt User Manual](https://visit-sphinx-github-user-manual.readthedocs.io/en/develop/index.html)

The appendix (repository layout, the details of each example, the shared
command-line interface and how the compute engine is launched) is on
[GitHub](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/README.md#appendix).

<!-- ksl-docs: end of the part the KSL user docs include (:end-before:) -->

---

## Appendix

### Repository Organization

Each example is self-contained in its own directory with the following structure:

- `ex*.py`: Python script demonstrating VisIt functionality
- `ex*_shaheen_runScript.sbat` and `ex*_ibex_runScript.sbat`: the two batch
  scripts every example carries. There is no separate template: copy whichever
  is closer to your scheduler and edit its `RUN CONFIGURATION` block, which is
  the only part that differs between examples.
- `README.md`: Detailed explanation of the example and how to run it
- Additional helper scripts like `createVisItMovie.sh` for post-processing

The `MODULES.sh` script provides a template for loading required modules on your HPC system. Modify this according to your system's module environment.

### Example Details

The examples progress from basic operations to more complex visualizations:

1. `ex00_visitQuery`: Data loading and introspection
    - Load datasets and query mesh information
    - Access variable metadata
    - Basic data inspection techniques

2. `ex01_visitScreenshot`: Basic visualization and output
    - Set up a basic visualization pipeline
    - Configure view and display properties
    - Save high-quality screenshots

3. `ex02_visitAnimation`: Camera animation
    - Create smooth camera movements
    - Configure animation settings
    - Generate image sequences for movies

4. `ex03_visitIsosurfaceAnimation`: Advanced visualization techniques
    - Create and animate isosurfaces
    - Work with multiple visualization objects
    - Time-varying visualization properties

5. `ex04_visitStreamlineAnimation`: Flow visualization
    - Generate and animate streamlines
    - Work with vector fields
    - Configure seed points and integration parameters

6. `ex05_visitMultiTimeStepFile`: Time-varying data
    - Load and process time-series data
    - Time-dependent visualization
    - Batch processing multiple timesteps

7. `ex06_visitLargeData`: Production visualization
    - Handle large-scale datasets
    - Optimize performance
    - Complex multi-stage visualization pipelines
    - Note: the rain water (QRAIN) plot uses fixed colour limits, because
      VisIt's automatic range changed in 3.5.0 (Testing/RUNBOOK.md,
      "ex06's QRAIN limits are fixed")

**Verification vignettes** -- these assert on what they produce and fail the
test suite when it changes, rather than only demonstrating a technique.

8. `ex07_visitScaling`: Scaling study through the compute engine
    - Isosurface extraction at varying node and rank counts
    - Database open, pipeline execution and render timed separately
    - Asserts zone counts and surface area are rank-invariant
    - Note: VisIt fuses reading and filtering into one pipeline execution,
      so its timing model differs from ex07_pvScaling's and the CSV records
      which model produced each row

9. `ex08_visitBackendCheck`: Offscreen context verification
    - Confirms the compute engine came up with the requested parallelism
    - Forces scalable (engine-side) rendering and requires a frame back,
      which is the real test that the engine built a usable offscreen
      context on the compute node
    - `--hw-accel` adds VisIt's hardware-accelerated offscreen request

10. `ex09_visitMeshTopologies`: One pipeline, four topologies
    - Unstructured tetrahedra, polydata, uniform grid, and a *deliberately
      ragged* multi-domain `.visit` database with unequal blocks
    - AMR is covered on the ParaView side only: VisIt's VTK reader does not
      consume `.vth`, and VisIt AMR needs Silo, Chombo or BoxLib

11. `ex10_visitColormapFidelity`: Colour tables and legends
    - Four configurations over one field: a built-in colour table by name, a
      custom continuous table read from `ex10_ember.ct`, the same table with
      `Pseudocolor` scaling set to `Log` over a range forced strictly
      positive, and a **discrete** table from `ex10_categorical.ct` applied
      to a derived integer field
    - Every configuration renders with its legend active, explicitly
      positioned, and given an explicit number format, because the legend is
      where colour table and format drift shows up first
    - The `.ct` files are parsed by the vignette and registered at run time
      with `AddColorTable()`; nothing is installed into `~/.visit`, and the
      files stay in VisIt's own format so they can also be dropped there and
      used from the GUI
    - Reads back the attributes it set, so a version where the set did not
      take is a failure rather than a different picture

12. `ex11_visitStateVerification`: Session round-trip
    - Restores a saved `.session` headlessly under Xvfb, steps the time
      slider, renders, and shuts the engine down cleanly
    - Catches a session that no longer restores after a VisIt upgrade

13. `ex12_visitExtractRegression`: Numbers, not pixels
    - `Query()` results per timestep written to a CSV, contour geometry
      written with VisIt's `ExportDatabase` utility, and rendered frames,
      all side by side
    - The CSV is declared with `ctx.add_numeric_extract()`, which routes it
      into `verify.compare_csv` for tolerance-based comparison instead of an
      image diff
    - `use_actual_data=0` queries the original mesh and `=1` the data after
      the Isosurface operator, so one plot yields both the input and the
      contour measurements
    - The volume-weighted mean is `Weighted Variable Sum / Volume`; both
      terms are carried in the CSV so a surprising mean can be diagnosed
      without re-running anything

14. `ex13_visitReadYourData`: Read your own data
    - The vignette first writes three files the way your own code might:
      `temperature.raw` (float32, no header), `pressure.npy` (a NumPy array)
      and `particles.csv` (columns `x,y,z,mass`);
      `data/make_read_your_data.py` shows how
    - A raw file is read through a BOV header: a few lines of text beside it
      that give the value type, byte order, number of values along each
      axis, the origin and the size of the box
    - A `.npy` file is read the same way: it is a short header followed by
      the raw values, so the BOV header's `BYTE_OFFSET` skips the header.
      VisIt's own Python needs no NumPy for this
    - The CSV is read by the PlainText reader, told that the first row holds
      the names and which columns are x, y and z
    - The check to make on your own data: the extents, node count and value
      range VisIt reports must be the ones you wrote

    ![Two temperature isosurfaces from the raw file, cut open](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/ex13_visitReadYourData/Testing/Baseline/ex13_visitReadYourData_raw.png?raw=true) ![A slice of the NumPy pressure array](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/ex13_visitReadYourData/Testing/Baseline/ex13_visitReadYourData_npy.png?raw=true) ![The CSV points, coloured by mass](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/ex13_visitReadYourData/Testing/Baseline/ex13_visitReadYourData_csv.png?raw=true)

15. `ex14_visitSliceClipProbe`: Slice, clip and Lineout, on `data/noise.silo`
    - The Slice operator cuts the field with the plane z = 0; `project2d = 0`
      keeps it in place in 3D
    - The Clip operator with `crinkleClip` keeps the whole zones on one side
      of a plane, so you can see inside the volume
    - `Lineout` with sampling on takes evenly spaced samples along the
      grid's diagonal into a curve window; the values come back from
      `GetPlotInformation()["Curve"]` and are saved to a CSV, and the curve
      window is saved as a chart
    - VisIt spaces N samples a length/N apart, so the last one falls one step
      short of the end point. ParaView's `PlotOverLine` includes both ends.
      The vignette checks the spacing

    ![A slice through the noise field at z = 0](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/ex14_visitSliceClipProbe/Testing/Baseline/ex14_visitSliceClipProbe_slice.png?raw=true) ![The noise field with the x > 0 half clipped away](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/ex14_visitSliceClipProbe/Testing/Baseline/ex14_visitSliceClipProbe_clip.png?raw=true)

16. `ex15_visitDerivedFields`: Derived quantities with expressions, on
    `data/noise.silo`
    - `DefineVectorExpression` builds a vortex from `coord(Mesh)`
    - `curl()`, `gradient()` and `q_criterion()` give its vorticity and
      Q-criterion; `q_criterion` takes the gradients of the three velocity
      components
    - the Isosurface operator on `q_criterion` shows the vortex core as a tube
    - `magnitude(curl(grad))` checks that ex04's gradient field has no
      vorticity
    - the largest vorticity and Q-criterion are checked against the exact
      values (2 and 1) within 3%; the vortex's largest vorticity and
      Q-criterion match ParaView's to about seven significant digits, and
      the other minima and maxima to about six. The curl of the gradient
      field is roundoff (about 1e-6 in both tools), so it is checked only to
      be small, not to match

    ![A slice coloured by the vortex's vorticity](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/ex15_visitDerivedFields/Testing/Baseline/ex15_visitDerivedFields_vorticity.png?raw=true) ![The Q-criterion isosurface around the vortex core](https://github.com/jameskress/Visualization_Vignettes/blob/master/VisIt_Vignettes/ex15_visitDerivedFields/Testing/Baseline/ex15_visitDerivedFields_qcriterion.png?raw=true)

### The shared command-line interface

Every vignette accepts the same flags. Run any of them with `--help` for the
full list.

| Flag | Purpose |
| :--- | :--- |
| `--machine {local,ibex,shaheen}` | Execution site. `local` runs in-process and launches no compute engine. |
| `--ranks N` / `--nodes N` | Passed to `OpenComputeEngine`. |
| `--partition` / `--account` / `--walltime` | Engine launch settings. |
| `--image-width` / `--image-height` | Output resolution. |
| `--data-dir` | Where the static datasets live (also `$VV_DATA_DIR`). |
| `--timesteps N` | Cap how many timesteps to process. |
| `--no-metrics` | Mark the run as throwaway. See `Testing/README.md`. |

> **Note on how the engine is launched.** These vignettes previously chose
> the machine by reading `sys.argv[4]`. The Shaheen submission scripts pass
> five positional arguments, so `argv[4]` held the walltime string and
> neither branch ever matched -- `OpenComputeEngine` was skipped and every
> Shaheen run executed serially on one core while reporting success. The
> named `--machine` flag replaces that. VisIt is never launched under
> `mpirun`: parallelism is the compute engine's job.

### Three VisIt behaviours that will otherwise cost you an afternoon

**1. `visit -cli` exits 250 whether it worked or not.** On a clean run, on a
Python traceback and on a crashed engine alike. The harness records the exit
code and ignores it, taking the verdict from the vignette's own results JSON
instead, and only when that file was written *after* the run started. The line
to read is `Vignette passed (results JSON status=ok)`.

**2. `-noconfig` leaves you 18 colour tables, not 157.** The suite always passes
it, so a baseline never depends on whose `~/.visit` blessed it, and a host
profile in there can silently start a *different VisIt install* with a different
engine topology, which is how one baseline in this repository spent two hours
looking corrupt. The cost is that 129 of VisIt's **own** tables, which ship as
`.ct` files under `$VISITARCHHOME/resources/colortables/`, are not loaded either:
`viridis`, `plasma`, `magma`, `Blues` and the rest. VisIt does not refuse an
unknown table name: it accepts it, fails the plot asynchronously, and every
query on that plot then returns `None`. Vignettes load what they need with
`vc.ensure_color_table()`, which reads the `.ct` out of the install.

**3. `getattr(visit_object, "name", default)` does not fall back.** VisIt's
attribute objects raise `ValueError`, not `AttributeError`, for an unknown field,
so the three-argument form propagates instead of returning the default, and
`dir()` on them raises too, so you cannot look first. Use `vc.visit_attr()`.

### Before the first run on a machine

```bash
export VISIT_PATH=/path/to/visit/bin
python3 ../Testing/prepare_machine.py --check   # non-zero exit if not ready
python3 ../Testing/prepare_machine.py           # build what is missing
```

ex11 needs a `.session` and a `.visit` index that are generated, not committed:
the session is locked to its VisIt version and the index holds absolute paths.
Neither failure announces itself, which is why there is a preflight.

### How the compute engine is launched

`OpenComputeEngine` needs different arguments depending on where the VisIt
client is running, and the difference is not cosmetic:

| Where the client runs | Launcher | Partition / account / walltime |
| :--- | :--- | :--- |
| Inside a Slurm allocation (`$SLURM_JOB_ID` set) -- a `.sbat` job or an `salloc` shell | `-l srun` | **Omitted.** A job step inherits them. |
| On a login node | `-l sbatch/srun` | Passed as `-p`, `-b`, `-t`. |

This follows the site's `~/.visit/customlauncher`. Its KAUST job submitters
engage only when three conditions hold at once:

```python
if self.parallelArgs.parallel and \
   self.sectorname().startswith("login") and \
   self.domainname() == "ibex.kaust.edu.sa":
```

The middle one splits every launch this repository makes into two cases.

**On a login node** the custom submitter takes over, and it is an `sbatch`
submitter with an `srun` sublauncher:

```python
def Executable(self):
    return ["sbatch"]
...
sbatch, sublauncher = self.LauncherAndSubLauncher()
if sublauncher == "srun":
    mpicmd = self.srun_args(args)
```

`LauncherAndSubLauncher()` splits the launcher name on `/`, so the string has
to be `sbatch/srun` for that branch to be taken; a bare `-l srun` would run
the engine on the login node itself. The account goes through `-b`, VisIt's
bank flag, because that is the field the submitter reads
(`self.parallel.bank` → `--account=`).

**Inside an allocation** -- which is where every `.sbat` script runs, because
`sbatch` has already put us on a compute node -- the custom submitter does
not engage. Asking for an `sbatch` launcher there would submit a second job
from inside the first and wait for it to schedule. `-l srun` starts the
engine as a job **step** of the allocation already held. Partition, account
and walltime are dropped in that case: a step inherits all three, and passing
them turns into `srun --partition=... --time=...`, which is redundant at best
and rejected outright when it disagrees with the allocation.

`Testing/vignette_common.py` decides this from `$SLURM_JOB_ID`, logs which
profile it chose, and warns when `--ranks`/`--nodes` exceed the allocation.

> **Keep the module version in step.** On Shaheen the customlauncher writes
> the engine's module load into the job file itself
> (`tfile.write("module load visit/3.4.1\n")`), hard-coded. If
> `VisIt_Vignettes/MODULES.sh` ever loads a different version, the client and
> the engine are different builds and the failure surfaces as a connection
> that opens and then dies on a protocol mismatch -- nothing in the message
> names a version. Change one and you must change the other.

> **ex09 needs one preparation step**: `pvbatch data/make_topology_datasets.py`
> generates the topology datasets. **ex11 needs a session**:
> `visit -cli -nowin -s ex11_make_state.py`, run once per VisIt version.


> **Ibex OS detection.** `VisIt_Vignettes/MODULES.sh` used to match only
> `"CentOS"` for the Ibex branch. Ibex has since moved to a RHEL 9 family OS
> -- the customlauncher's own `sbatch` path says so:
> `/opt/slurm/cluster/ibex/install-v2/RedHat-9/bin/sbatch` -- so a
> CentOS-only test fell through to the error branch, and because the file is
> *sourced* rather than executed, its `exit 1` terminated the whole batch job
> with a message about an unrecognised operating system. Rocky, RHEL and
> AlmaLinux are matched alongside CentOS now, and the CentOS case is kept so
> an older node still works.
