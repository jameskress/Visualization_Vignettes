# Gray-Scott miniapp: build and run guide

The detailed, step-by-step recipes for running and building the miniapp. The
[miniapp README](../README.md) is the short overview and has a
[getting started](../README.md#getting-started-pick-your-path) guide; start
there if you are new. Paths below are as they were written; the CMake presets
in the README are the recommended way to configure.

## In this guide

| Section | Read it when you want to... |
| :--- | :--- |
| [Running with Docker](#running-with-docker) | run everything from the prebuilt image, on Linux, macOS or Windows, without building (start here) |
| [Building the image from source](#3-for-developers-building-the-image-from-source) | change the image or build it yourself (hours) |
| [How to build locally](#how-to-build-locally) | build Catalyst, Ascent, ADIOS2, Kombyne and the miniapp on your own machine |
| [Running with ADIOS2](#running-with-adios2-io-andor-checkpointing) | write BP5 files, stream in transit with SST, or checkpoint and restart |
| [Running with VTK](#running-with-vtk) | write `.pvti` files to open in ParaView afterwards |
| [Running with Catalyst](#running-with-catalyst) | save data or render images with ParaView Catalyst, or connect ParaView live |
| [Running with Ascent](#running-with-ascent) | render images or save data with Ascent |
| [Running with Kombyne](#running-with-kombyne) | use Kombyne-lite (not in the Docker image) |
| [Performance timers](#performance-timers-and-visualization) | time each backend and plot the timings |
| [Configuring the simulation](#configuring-the-gray-scott-simulation) | change the grid size, steps, physics parameters, or try example patterns |

Every "Running with ..." section follows the same pattern: configure a
settings file, run the simulation, check the output.


This is a 3D 7-point stencil code to simulate the following [Gray-Scott
reaction diffusion model](https://doi.org/10.1126/science.261.5118.189):

```text
u_t = Du * (u_xx + u_yy + u_zz) - u * v^2 + F * (1 - u)  + noise * randn(-1,1)
v_t = Dv * (v_xx + v_yy + v_zz) + u * v^2 - (F + k) * v
```

A reaction-diffusion system is a system in which a dynamical system is attached to a diffusion equation, and it creates various patterns. This is an equation that simulates the chemical reaction between the chemicals $U$ and $V$. $U$ is called the activator and $V$ is called the repressor.

## Running with Docker

This project provides a self-contained, portable, and reproducible scientific software environment using Docker. It includes pre-compiled versions of **ParaView**, **ADIOS2**, **Ascent**, and the **Gray-Scott Miniapp**, ensuring that users can run complex in-situ visualization workflows without needing to build the dependencies themselves.

The Docker image can be built and run on **Linux, macOS, and Windows**.

### 1. Prerequisites

The only prerequisite is to have Docker installed on your system.

* **Windows / macOS:** Install [**Docker Desktop**](https://www.docker.com/products/docker-desktop/).

* **Linux:** Install [**Docker Engine**](https://docs.docker.com/engine/install/). It is also recommended to complete the [post-installation steps](https://docs.docker.com/engine/install/linux-postinstall/) to run Docker without `sudo`.

## 2. Quick Start: Running the Pre-Built Image (Recommended)

This is the fastest and easiest way to get started. This workflow downloads the ready-to-use image, saving you hours of compilation time.

### Step 2.1: Download the Pre-Built Image

Open a terminal or command prompt and run the following command to download the complete environment from the project's public GitHub Container Registry.

```bash
docker pull ghcr.io/jameskress/visualization_vignettes:latest
```

### Step 2.2: Run Simulations and Access Files

To run the container, you will create a "shared folder" that links a directory on your computer to a directory inside the container. This makes it easy to access your output files and resolves file permission issues.

1. **Create a results folder and start the container.** The folder is shared with the container as `/app/data`, so what the miniapp writes there appears on your computer. Each command creates a new folder, `gray-scott-run`, in your home folder (outside any git clone, so cleaning a clone cannot delete your results) and starts the container only if the folder was created. If the folder already exists, nothing starts: pick another name, or remove the old folder first, so an earlier run is never overwritten. Docker Desktop on Windows maps file ownership itself.

   **On Linux or macOS:**

   ```bash
   mkdir "$HOME/gray-scott-run" && docker run -it --rm -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) -v "$HOME/gray-scott-run:/app/data" ghcr.io/jameskress/visualization_vignettes:latest
   ```

   **On Windows (PowerShell):**

   ```powershell
   if (New-Item -ItemType Directory "$HOME\gray-scott-run" -ErrorAction Continue) { docker run -it --rm -v "$HOME\gray-scott-run:/app/data" ghcr.io/jameskress/visualization_vignettes:latest }
   ```

   **On Windows (Command Prompt `cmd.exe`):**

   ```cmd
   mkdir "%USERPROFILE%\gray-scott-run" && docker run -it --rm -v "%USERPROFILE%\gray-scott-run:/app/data" ghcr.io/jameskress/visualization_vignettes:latest
   ```

   You are now inside the container with a clean command prompt: `vizuser@<container_id>:/app/data$`.

   If `docker run` fails after the folder was made (for example, Docker is not running), fix the problem and run only the `docker run ...` part again: the folder now exists, so the whole command would stop at the first step. On Linux with SELinux (Fedora, RHEL), if the container cannot write to the folder, add `:z` to the mount, `-v "$HOME/gray-scott-run:/app/data:z"`; this relabels the folder for container use, so use it only on a folder you keep for results. In PowerShell, a folder that already exists prints an error and the container does not start.

2. **Set Up Your Run Directory:** The container includes a script to easily copy the application and its default settings into your shared folder. Run it once per folder: it overwrites files of the same name.

   ```bash
   # Inside the container, set up your run directory
   setup_rundir.sh
   ```

   You will now see the `gray-scott` executable and all the `settings-*.json` files in your shared directory.

3. **Run a Simulation:** Now you can run the simulation using the local executable and settings files.

   ```bash
   # Navigate to the shared data directory
   cd /app/data

   # Run the simulation using the local executable and settings files
   mpirun -np 2 ./gray-scott --settings-file=./settings-catalyst-insitu.json
   ```

4. **Exit and Access Your Files:** When the simulation is done, exit the container.

   ```bash
   exit
   ```

   Your output files (images, VTK files, etc.) are now in your results folder on your computer (`gray-scott-run`, or the name you chose); the Catalyst in situ example writes its images to the `datasets/` folder inside it. Every example settings file runs in the image except `settings-kombyne.json`: Kombyne is not in the image (it needs its own licence).

### 3. For Developers: Building the Image from Source

Follow these instructions if you need to modify the environment or build the image yourself.

> **Warning:** This build process compiles several large scientific libraries. It can take a **very long time** (potentially several hours) and will consume a significant amount of disk space.

#### Step 3.1: Clone and Build the Image

1. **Clone this Repository:**

   ```bash
   git clone https://github.com/jameskress/Visualization_Vignettes.git
   cd Visualization_Vignettes
   ```

2. **Build the Image:** From the root directory of the repository, run the following command. This will create a local Docker image named `visualization-vignettes-app`.

   ```bash
   docker build -t visualization-vignettes-app .
   ```

#### Step 3.2: Run Simulations and Access Files

This workflow is an identical to the user workflow, but you will use your locally-built image name (`visualization-vignettes-app`) instead of the full registry path.

1. **Create a results folder and start the container**, as in the quick start but with your image name. Each command creates a new folder, `gray-scott-run`, in your home folder (outside any git clone, so cleaning a clone cannot delete your results) and starts the container only if the folder was created. If the folder already exists, nothing starts: pick another name, or remove the old folder first, so an earlier run is never overwritten. Docker Desktop on Windows maps file ownership itself.

   **On Linux or macOS:**

   ```bash
   mkdir "$HOME/gray-scott-run" && docker run -it --rm -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) -v "$HOME/gray-scott-run:/app/data" visualization-vignettes-app
   ```

   **On Windows (PowerShell):**

   ```powershell
   if (New-Item -ItemType Directory "$HOME\gray-scott-run" -ErrorAction Continue) { docker run -it --rm -v "$HOME\gray-scott-run:/app/data" visualization-vignettes-app }
   ```

   **On Windows (Command Prompt `cmd.exe`):**

   ```cmd
   mkdir "%USERPROFILE%\gray-scott-run" && docker run -it --rm -v "%USERPROFILE%\gray-scott-run:/app/data" visualization-vignettes-app
   ```

   If `docker run` fails after the folder was made (for example, Docker is not running), fix the problem and run only the `docker run ...` part again: the folder now exists, so the whole command would stop at the first step. On Linux with SELinux (Fedora, RHEL), if the container cannot write to the folder, add `:z` to the mount, `-v "$HOME/gray-scott-run:/app/data:z"`; this relabels the folder for container use, so use it only on a folder you keep for results. In PowerShell, a folder that already exists prints an error and the container does not start.

2. **Set Up and Run a Simulation:**

   ```bash
   # Inside the container, set up your run directory
   setup_rundir.sh

   # Run the simulation
   mpirun -np 2 ./gray-scott --settings-file=./settings-catalyst-insitu.json
   ```

3. **Exit and Access Your Files:**

   ```bash
   exit
   ```

## How to build locally

Make sure `MPI`, and `VTK` are installed. These are non-optional dependencies. You can also enable `Catalyst`, `Ascent`, or `Kombyne` for more visualization options.

`ADIOS2` is required for checkpointing and for restarting a sim from a given checkpoint. If `ADIOS2` is not enabled then the checkpoint and restart options will be ignored in the settings.

### Catalyst

The easiest way to get `Catalyst` and `VTK` is to use the `ParaView Superbuild`. This will also enable easy live viewing from `Catalyst` in `ParaView`.

```bash
# Catalyst needs to be built with the SAME MPI compiler as gray-scott

git clone --recursive https://gitlab.kitware.com/paraview/paraview-superbuild.git
cd paraview-superbuild
git checkout v6.0.0
git submodule update --init --recursive   # match the submodules to the tag
cd ..
mkdir paraview-build
cd paraview-build
ccmake -DCMAKE_BUILD_TYPE=RelWithDebInfo -DUSE_SYSTEM_mpi=ON -DUSE_SYSTEM_python3=ON -DENABLE_catalyst=ON -DENABLE_mpi=ON -DENABLE_netcdf=ON -DENABLE_hdf5=ON -DENABLE_python3=ON -DENABLE_openmp=ON  ../paraview-superbuild
make -j
```

### Ascent

To build `Ascent`, follow one of the methods listed in the [documentation](https://ascent.readthedocs.io/en/latest/#). Below is the method that we have tested.

```bash
git clone --recursive https://github.com/alpine-dav/ascent.git
cd ascent
env prefix=build env enable_mpi=ON enable_openmp=ON  ./scripts/build_ascent/build_ascent.sh
export Ascent_DIR=/home/kressjm/packages/ascent/build/install/ascent-checkout/lib/cmake/ascent
```

### ADIOS2

To build `ADIOS2`, follow one of the methods listed in the [documentation](https://adios2.readthedocs.io/en/latest/). Below is the method that we have tested.

```bash
git clone https://github.com/ornladios/ADIOS2.git
mkdir adios2-build
cd adios2-build
cmake ../ADIOS2/ -DADIOS2_USE_MPI=ON -DADIOS2_BUILD_EXAMPLES=ON -DCMAKE_INSTALL_PREFIX=../adios2-install
make -j install
```

### Kombyne

`Kombyne` is a closed source, commercial in situ product from Intelligent Light. Its free `Kombyne-lite` version, which this repo uses, is distributed only as prebuilt binaries, so it cannot be included in this repo or the Docker image. Get your own copy from the [Kombyne Lite downloads page](https://www.ilight.com/kombyne-lite-downloads-4/). We use version 1.5 (`kombynelite-v1.5-linux-x86_64`).

```bash
cd /path/to/install
tar zxvf kombynelite-v1.5-linux-x86_64.tar.gz   # the name of the file you downloaded
# In your CMake configuration, point at its package config, for example:
# -Dkombynelite_DIR=/path/to/install/kombynelite-v1.5-linux-x86_64/lib/cmake/kombynelite
```

**MPI.** The Lite archive was built with Open MPI (2.1.1, GCC 7.5, Ubuntu 18.04; see its `docs/kombyne_package_info.txt`) and calls Open MPI symbols directly. It links only against an Open MPI that has the C++ bindings (`mpi_cxx`):

* Workstation (KW61316): the system Open MPI 4.1.2 works.
* Ibex: the system Open MPI has no `mpi_cxx`; build one with `--enable-mpi-cxx` (`sites/ibex/README.md`).
* Shaheen III: it does not link with Cray MPICH (`undefined reference to 'ompi_mpi_int'`), so Kombyne-lite does not run there. All Kombyne runs so far, including the 2026 WOIV paper's, were on Ibex. Running on Shaheen needs a Kombyne build from source.

The Lite archive also carries its own Conduit (0.5.1), which is why `ENABLE_ASCENT` and `ENABLE_KOMBYNELITE` cannot both be on.

**Another Kombyne, through the public API stub.** Intelligent Light publishes [kombyne-stub](https://github.com/Intelligent-Light/kombyne-stub), a small open source (BSD-3) library with the whole Kombyne C API. It draws nothing itself: when the run starts it loads the real `libkombyne.so` and passes every call on. Use it if you have a Kombyne that comes as `libkombyne.so`; use Kombyne-lite, which is a static library, as above. `gray-scott` then builds without any Kombyne installed:

```bash
git clone https://github.com/Intelligent-Light/kombyne-stub.git /path/to/kombyne-stub
git -C /path/to/kombyne-stub checkout bf20df6   # the version tested here
# In your CMake configuration, instead of ENABLE_KOMBYNELITE and kombynelite_DIR:
# -DENABLE_KOMBYNE_STUB=ON -DKOMBYNE_STUB_DIR=/path/to/kombyne-stub
# When you run:
export LD_LIBRARY_PATH=/directory/with/libkombyne.so${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
```

* `libkombyne.so` must be built with the same MPI as `gray-scott`. The stub does not remove that requirement.
* Ascent stays off with the stub too: a Kombyne with its own Conduit beside Ascent's is not tested.
* `metadata.json` records the stub's commit as the backend version and the path of the `libkombyne.so` that was loaded as `implementation_library`.
* Tested on the workstation with Kombyne-lite 1.5 repackaged as a `libkombyne.so`: the images were identical to those of the Kombyne-lite build. With Cray MPICH (Shaheen, two nodes), only the build and the stops on errors are tested, as no Kombyne there works with that MPI. Not yet tested with a full Kombyne.

### Building Gray-Scott with CMake presets (recommended)

The miniapp ships `CMakePresets.json` (CMake 3.22 or newer). The presets keep every optional backend off and put each build under `build/<preset>`. The one machine-local path, `VTK_DIR` (VTK from your ParaView build), goes in a `CMakeUserPresets.json` next to it, which git ignores; copy `CMakeUserPresets.json.example` and edit the path.

```bash
cd Miniapps/gray-scott
cp CMakeUserPresets.json.example CMakeUserPresets.json   # then set VTK_DIR in it
cmake --list-presets
cmake --preset my-host-cpu
cmake --build --preset my-host-cpu -j
mpirun -np 2 build/my-host-cpu/gray-scott --settings-file=configs/miniapp-settings/settings-none.json
```

Presets: `host-cpu` (Release), `host-cpu-debug`, `host-cpu-timers` (Release with `ENABLE_TIMERS`). `ENABLE_GPU` exists and is off; it does nothing until the GPU work (#38). Backends are turned on in your user preset with `ENABLE_CATALYST`, `ENABLE_ASCENT`, `ENABLE_ADIOS2` or `ENABLE_KOMBYNELITE` (or `ENABLE_KOMBYNE_STUB`) plus their `_DIR` paths.

### Building Gray-Scott by hand

> 💡 **Note:** `Ascent` and `Kombyne` cannot be enabled at the same time due to library conflicts.

```bash
cd <path_to_gray-scott>
mkdir build
cd build
cmake \
-Dcatalyst_DIR=/home/kressjm/packages/paraview-src/build_5.13.3/install/lib/cmake/catalyst-2.0 \
-DVTK_DIR=/home/kressjm/packages/paraview-src/build_5.13.3/install/lib/cmake/paraview-5.13/vtk \
-DAscent_DIR=/home/kressjm/packages/ascent/build/install/ascent-checkout/lib/cmake/ascent \
-DADIOS2_DIR=/home/kressjm/packages/Visualization_Vignettes/adios2-build \
-Dkombynelite_DIR=/home/kressjm/packages/kombynelite-v1.5-linux-x86_64/lib/cmake/kombynelite \
-DENABLE_TIMERS=1 \
-DCMAKE_BUILD_TYPE=DEBUG \
-DENABLE_ASCENT=ON \
-DENABLE_CATALYST=ON \
-DENABLE_ADIOS2=ON \
-DENABLE_KOMBYNELITE=OFF \
-DCMAKE_INSTALL_PREFIX=../install \
../

make
make install
```

Running `make install` will move all the interesting settings and implementation specific scripts into the `install` directory for easy use.

### Building In Transit Analysis Code (Optional)

In order to enable in-transit visualization, we have created a reader code that connects to the simulation's ADIOS2 data stream. It leverages Ascent for visualization and allows for powerful `MxN` analysis where `M` simulation ranks are analyzed by `N` analysis ranks.

This is an optional extension to Gray-Scott, if you want to test in transit visualization and experience the data staging capabilities of `ADIOS` you will need to build this extension.

#### Step 1: Dependencies

The reader requires the following libraries to be installed. Follow the instructions in this `README` to get them ready:

* MPI
* ADIOS2
* Ascent (& Conduit, which is part of the Ascent build)

#### Step 2: Configure and Build

If you have `ADIOS2` and `Ascent` built all you have to do is enable one more flag in the main cmake invocation to enable the analysis reader.

```bash
-DBUILD_ANALYSIS_READER=ON
```

For example:

```bash
cd <path_to_gray-scott>
mkdir build
cd build
cmake \
-Dcatalyst_DIR=/home/kressjm/packages/paraview-src/build_5.13.3/install/lib/cmake/catalyst-2.0 \
-DVTK_DIR=/home/kressjm/packages/paraview-src/build_5.13.3/install/lib/cmake/paraview-5.13/vtk \
-DAscent_DIR=/home/kressjm/packages/ascent/build/install/ascent-checkout/lib/cmake/ascent \
-DADIOS2_DIR=/home/kressjm/packages/Visualization_Vignettes/adios2-build \
-DENABLE_TIMERS=1 \
-DCMAKE_BUILD_TYPE=DEBUG \
-DENABLE_ASCENT=ON \
-DENABLE_CATALYST=ON \
-DENABLE_ADIOS2=ON \
-DENABLE_KOMBYNELITE=OFF \
-DBUILD_ANALYSIS_READER=ON \
-DCMAKE_INSTALL_PREFIX=../install \
../

make
make install
```

---

## Running with ADIOS2 I/O and/or Checkpointing

`ADIOS2` is an optional dependency that enables high-performance, parallel I/O. If enabled during compilation, it provides two major features:

1. **High-Performance Visualization Output:** Writing data to scalable and self-describing ADIOS BP files.
2. **Checkpoint/Restart:** The ability to save and restore the complete simulation state.

The behavior of the ADIOS2 engine (e.g., transport method, performance tuning) can be modified at runtime by editing the **`/configs/adios2_configs/adios2.xml`** file, without needing to recompile the simulation.

### High-Performance Data Output

The ADIOS2 writer adds **Fides** metadata directly into the output BP file. This schema allows visualization tools like ParaView to understand the parallel data layout and correctly interpret the grid structure. The writer also embeds all simulation parameters as attributes, ensuring the data is fully self-describing for provenance and reproducibility.

#### Step 1: ⚙️ Configure the Writer

To use the ADIOS2 writer, you must set the `output_type` to `"adios"` in your JSON settings file. You can choose one of three data handling strategies:

| Strategy                    | Description                                                                                                                                  | JSON Flags                                               |
| :-------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------- |
| **Zero-Copy (Recommended)** | Highest performance. ADIOS2 reads data directly from the simulation's memory, avoiding any data copies.                                      | `"adios_memory_selection": true`, `"adios_span": false`  |
| **ADIOS-Managed (Span)**    | ADIOS2 provides a memory buffer, and the application copies its data into it. Avoids memory allocations in the application's I/O path.       | `"adios_memory_selection": false`, `"adios_span": true`  |
| **Local Copy (Default)**    | A local copy of the data is created and passed to ADIOS2. Easiest to understand but less performant due to the extra memory allocation/copy. | `"adios_memory_selection": false`, `"adios_span": false` |

#### Step 2: 🚀 Execute the Simulation

Once your settings file is configured, create a run directory and execute the simulation.

```bash
# Navigate to your project's installation directory
cd <path_to_install>

# Create a dedicated directory for the run
mkdir run-adios
cd run-adios

# Link the adios2.xml config file into the run directory
ln -s ../configs/adios2_configs/adios2.xml .

# Run the simulation (example uses the zero-copy settings)
mpirun -np 16 ../gray-scott --settings-file=../configs/miniapp-settings/settings-adios-memselect.json
```

#### Step 3: ✅ Verify and Visualize

You can inspect the contents of the output file with the `bpls` command-line tool and visualize the data in ParaView.

1. **Inspect with `bpls`:**

    ```bash
    bpls -al gs-adios-memselect.bp
    ```

    <details>
    <summary>Click to see sample bpls output</summary>

    ```bash
    File info:
      of variables:   3
      of attributes:  15
      statistics:     Min / Max

      attribute: F
        type:      double
        value:     0.01

      attribute: k
        type:      double
        value:     0.05

      attribute: adios_memory_selection
        type:      string
        value:     true

      attribute: Fides_Data_Model
        type:      string
        value:     uniform

      ... and so on for all other attributes ...
    ```

    </details>

2. **Visualize in ParaView (Not applicable to restart files):**
    1. Open your `.bp` file in ParaView (e.g., `gs-adios-memselect.bp`).
    2. In the "Open File" dialog, make sure to select the **`ADIOS2FidesReader`** or **`FidesReader`** depending on ParaView version.
    3. In the fides reader click the option that says **`Create shared points`**.
    4. The output of the reader will be a continuous grid ready for further visualization.

---

### Checkpoint & Restart (N-to-M)

The Gray-Scott miniapp utilizes ADIOS2 Global Arrays for checkpointing. This allows you to perform **N-to-M restarts**: you can generate a checkpoint file on $N$ processors and restart the simulation on $M$ processors without losing spatial awareness.

#### Restarts work for any rank count that fits the grid (fixed in #12)

Earlier versions required `L` to divide evenly by the MPI processor grid, because the checkpoint code computed each rank's offsets without the remainder the simulation itself uses, and because a restart repeated the checkpointed step. Both are fixed: checkpoints use the simulation's own offsets and store the number of completed steps. A checkpoint written on 3 ranks with `L = 65` and restarted on 2 ranks gives a field bitwise identical to an uninterrupted run.

**Regenerate checkpoints written before this fix.** The reader cannot tell an old file from a new one, and does not repair it. An old checkpoint written on a rank grid that did not divide `L` can have overlapping blocks and unwritten points, and any old checkpoint written mid-run is labelled one step early. Restarting from either gives wrong fields without an error.

The one limit: the solver stops at start-up if the MPI process grid has more ranks than `L` points along any axis, since every rank must own at least one point per axis. That applies to the restarted run as to any other. Power-of-two rank counts are still a good habit for performance (balanced blocks), but no longer needed for correctness.

#### ✅ Recommended Hardware Mapping (e.g., AMD Genoa / Rome)

For balanced blocks on 192-core or 128-core nodes, a power-of-two MPI task count still works well:

For a 192-core node (like Shaheen III), use **32 MPI Tasks × 6 OpenMP Threads**. This fully utilizes the hardware while ensuring your total rank count remains a pure power of 2, guaranteeing perfect grid division for any `L` that is also a power of 2.

```bash
# Example SLURM Script (192-core node)
#SBATCH --nodes=256
#SBATCH --ntasks-per-node=32   # Power of 2!
#SBATCH --cpus-per-task=6      # 32 * 6 = 192 cores used

export OMP_NUM_THREADS=6
export OMP_PLACES=cores
export OMP_PROC_BIND=close

# Launch
srun --ntasks-per-node=32 --cpus-per-task=6 ./gray-scott --settings-file=settings.json
```

#### Step 1: ⚙️ Configure Checkpointing

To save or restore a simulation, edit the relevant flags in your JSON settings file.

* **To Save Checkpoints:**

  * `"checkpoint": true`

  * `"checkpoint_freq": 100` (Save every 100 steps)

  * `"checkpoint_output": "ckpt.bp"` (The output filename)

* **To Restart from a Checkpoint:**

  * `"restart": true`

  * `"restart_input": "ckpt.bp"` (The file to read from)

#### Step 2: 🚀 Execute the Simulation

Run the simulation. If you followed the hardware mapping advice above, you can safely restart this on any node count that is a power of 2!

```bash
# Example command to restart from a checkpoint
mpirun -np 32 gray-scott --settings-file=settings-vtk-pvti.json --logging-level=INFO
```

#### Step 3: ✅ Verify the Restart

The console will print messages confirming that it is reading the checkpoint file and restarting from the correct step.

<details>
<summary>Click to see sample restart output</summary>

```bash
(   0.258s) [Rank_0         ]            restart.cpp:81    INFO| Attempting to restart from file: ckpt.bp
(   0.318s) [Rank_0          ]            restart.cpp:124   INFO| Successfully read checkpoint. Restarting from step 10000
(   0.269s) [Rank_0         ]                main.cpp:239   INFO| Restarting simulation from step 10000

========================================
grid:                 128x128x128
restart:          from step 10000
...
========================================
```

</details>

---

## Running with VTK

VTK is a mandatory dependency of this code. We use it for logging and for basic output from the simulation. Below is how to run the `pvti` writer with Gray-Scott.

### How to run with the `pvti` writer

This is the standard output method using the mandatory VTK dependency. It saves the full simulation grid as a series of parallel VTK Image Data (`.pvti`) files, which are ideal for basic post-processing and analysis in visualization tools like ParaView.

### Step 1: ⚙️ Configure Settings

This run mode uses the **`settings-vtk-pvti.json`** configuration file. Before running, ensure the `output_type` within this file is set to `"pvti"`.

#### Step 2: 🚀 Execute the Simulation

Once the settings are confirmed, you can execute the simulation. It's good practice to create a separate directory for each run.

```bash
# Navigate to your project's installation directory
cd <path_to_install>

# Create a dedicated directory for the run
mkdir run-vtk
cd run-vtk

# Run the simulation with 32 processes using the vtk settings file
mpirun -np 32 ../gray-scott --settings-file=../settings-vtk-pvti.json --logging-level=INFO
```

#### Step 3: ✅ Verify the Output

The console will display the run parameters and confirm that the simulation is writing output at each `plotgap` step. In your `run-vtk` directory, you will find a `.pvti` file for each output step, along with the corresponding `.vti` files containing the partitioned data.

<details>
<summary>Click to see sample output</summary>

```bash
========================================
grid:                 64x64x64
restart:              no
steps:                100
plotgap:              10
F:                    0.01
k:                    0.05
dt:                   2
Du:                   0.2
Dv:                   0.1
noise:                1e-07
output_file_name:     grayScott-%04ts.vti
output_type:          pvti
...
process layout:       4x4x2
local grid size:      16x16x32
========================================
(   0.336s) [Rank_0          ]               main.cpp:273   INFO| Simulation at step 10 writing output step     1
(   0.358s) [Rank_0          ]               main.cpp:273   INFO| Simulation at step 20 writing output step     2
(   0.374s) [Rank_0          ]               main.cpp:273   INFO| Simulation at step 30 writing output step     3
```

</details>

---

## Running with Catalyst

Catalyst is an optional dependency and will allow you to use the power of ParaView to create great visualization pipelines and renderings. Below are some examples on ways to use Catalyst.

### How to run with catalyst file writer

This method uses Catalyst's file I/O capabilities to save the simulation's output data directly to disk as VTK partitioned datasets (`.vtpd`). This is useful for capturing the full dataset at specific timesteps for post-processing and analysis in ParaView or other visualization tools.

> 💡 **Note:** You must edit the settings file to provide the correct paths for your Catalyst installation.

#### Step 1: ⚙️ Configure Settings

Before running, you must edit the **`configs/miniapp-settings/settings-catalyst-file-io.json`** file.

1. Ensure the `output_type` is set to `"catalyst_io"`.
2. Set the `catalyst_lib_path` to the absolute path of your ParaView/Catalyst library installation.

#### Step 2: 🚀 Execute the Simulation

Once your settings file is configured, create a run directory and execute the simulation using `mpirun`.

```bash
# Navigate to your project's installation directory
cd <path_to_install>

# Create a dedicated directory for the run
mkdir run-catalyst-io
cd run-catalyst-io

# Run the simulation with 4 processes
mpirun -np 4 ../gray-scott --settings-file=../settings-catalyst-file-io.json --logging-level=INFO
```

#### Step 3: ✅ Verify the Output

If successful, the console will display the run parameters and confirm that the simulation is writing output at each `plotgap` step. You will find the generated `.vtpd` files inside your `run-catalyst-io` directory.

ParaView 6.2 prints `Legacy formatting pattern detected` for an output name such as `grayScott-%04ts.vtpd` and suggests `grayScott-{timestep:04d}.vtpd`. The warning is harmless: the old pattern still works, and the shipped settings keep it so they also run with older ParaView builds.

<details>
<summary>Click to see sample output</summary>

```bash
========================================
grid:                 64x64x64
restart:              no
checkpoint:           no
steps:                100
burn_in_steps:        0
plotgap:              10
F:                    0.01
k:                    0.05
dt:                   2
Du:                   0.2
Dv:                   0.1
noise:                1e-07
output_file_name:     grayScott-%04ts.vtpd
output_type:          catalyst_io
overwrite_last_step:  no
catalyst_script_path:
catalyst_lib_path:    /path/to/paraview/install/lib/catalyst
adios_config:
adios_span:           no
adios_memory_selection: no
process layout:       2x2x1
local grid size:      32x32x64
========================================
(   0.537s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 0
(   0.555s) [pvbatch.0       ]vtkInSituPipelineIO.cxx:158   WARN| Legacy formatting pattern detected. Please replace 'grayScott-%04ts.vtpd' with 'grayScott-{timestep:04d}.vtpd'.
(   0.573s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 1
(   0.573s) [pvbatch.0       ]vtkInSituPipelineIO.cxx:158   WARN| Legacy formatting pattern detected. Please replace 'grayScott-%04ts.vtpd' with 'grayScott-{timestep:04d}.vtpd'.
...
```

</details>

---

### How to run with catalyst in situ

This guide explains how to run the simulation with live, in-situ visualization and data extraction using ParaView Catalyst.

> 💡 **Note:** You must edit the settings file to provide the correct paths for your Catalyst installation.

#### Step 1: ⚙️ Configure Your Pipeline

Before running, you must edit the **`configs/miniapp-settings/settings-catalyst-insitu.json`** file.

1. Set the `catalyst_lib_path` to the absolute path of your ParaView/Catalyst library installation.
2. Set the `catalyst_script_path` to the absolute path of the pipeline script you wish to use from the options below.

##### Available Pipeline Scripts

Choose one of the following scripts for your analysis:

| Script                       | Description                                                                                                                                                                                           |
| :--------------------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `catalyst-extract-jpg.py`    | **(Image Export)** Creates a full volume rendering colored by the 'v' scalar field and saves the visualization as a JPG image at each timestep.                                                       |
| `catalyst-multi-pipeline.py` | **(Advanced Visualization)** Renders both a semi-transparent volume of the full dataset and a solid clipped surface to reveal internal structures, saving the result as a PNG image at each timestep. |
| `catalyst-save-data.py`      | **(Data Export)** Saves the mesh and fields as a VTK file at each timestep. Ideal for post-hoc analysis.                                                                                              |

#### Step 2: 🚀 Execute the Simulation

Once your settings file is configured, create a run directory and execute the simulation using `mpirun`.

```bash
# Navigate to your project's installation directory
cd <path_to_install>

# Create a dedicated directory for the run
mkdir run-catalyst-insitu
cd run-catalyst-insitu

# Run the simulation with 4 processes
mpirun -np 4 ../gray-scott --settings-file=../settings-catalyst-insitu.json --logging-level=INFO
```

#### Step 3: ✅ Verify the Output

If the simulation starts correctly, your console will display the run parameters, confirming which Catalyst script is being used.

<details>
<summary>Click to see sample output</summary>

```bash
========================================
grid:                 64x64x64
restart:              no
checkpoint:           no
steps:                100
burn_in_steps:        0
plotgap:              10
F:                    0.01
k:                    0.05
dt:                   2
Du:                   0.2
Dv:                   0.1
noise:                1e-07
output_file_name:
output_type:          catalyst_insitu
overwrite_last_step:  no
catalyst_script_path: catalyst-extract-jpg.py
catalyst_lib_path:    /path/to/paraview/install/lib/catalyst
adios_config:
adios_span:           no
adios_memory_selection: no
process layout:       2x2x1
local grid size:      32x32x64
========================================
(   0.508s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 0
(   3.311s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 1
(   4.418s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 2
...
```

</details>

---

### How to run with catalyst in situ and connect live (locally or on remote host)

This guide explains how to connect a ParaView GUI to the simulation in real-time. This allows you to interactively inspect data, change visualization parameters, and view results as they are being generated, either on your local machine or from a remote server.

> 💡 **Note:** You must edit the settings file to provide the correct paths for your Catalyst installation.

#### Step 1: ⚙️ Configure the Simulation

First, prepare the simulation environment. This involves editing the configuration file and setting an environment variable to tell the simulation where to find your ParaView session.

1. **Edit the settings file:** Open **`configs/miniapp-settings/settings-catalyst-insitu.json`**.

    * Set the `catalyst_lib_path` to the absolute path of your ParaView/Catalyst library installation.
    * Set the `catalyst_script_path` to the absolute path of the pipeline script you wish to use (e.g., `catalyst-multi-pipeline.py`).

2. **Prepare the run directory:** In your terminal, create a directory for the run and set the `CATALYST_CLIENT` environment variable. This variable must be the **IP address of the machine running the ParaView GUI**.

    ```bash
    # Navigate to your project's installation directory
    cd <path_to_install>

    # Create a dedicated directory for the run
    mkdir run-catalyst-live
    cd run-catalyst-live

    # Set the viewer's IP address (e.g., localhost or a remote IP)
    export CATALYST_CLIENT=<your_viewer_IP_address>
    ```

#### Step 2: 🖥️ Set Up the ParaView Viewer

Next, open the ParaView application and prepare it to receive the connection from the simulation.

1. **Launch ParaView:** Start the ParaView GUI on your viewing machine.

2. **Start the Catalyst Connection:**
    * Go to the menu `Catalyst` -> `Connect`.
    * ParaView will now pause and wait for the simulation to connect to it.

> **💡 Important MPI Note:** If your simulation will run in parallel with MPI (e.g., `mpirun -np 4`), you must first start a parallel ParaView server (`pvserver`) and connect to it. If you skip this, you will only see data from a single process.
>
> 1. In a **separate terminal**, start `pvserver`: `mpirun -np 4 pvserver`
> 2. In the ParaView GUI, connect to this server (`File` -> `Connect`).
> 3. _Then_, proceed with `Catalyst` -> `Connect`.

#### Step 3: 🚀 Run the Simulation & View Results

Finally, with ParaView waiting for a connection, go back to your first terminal and launch the simulation.

```bash
# This command is run in the same terminal where you set CATALYST_CLIENT
mpirun -np 4 ../gray-scott --settings-file=../settings-catalyst-insitu.json --logging-level=INFO
```

<details>
<summary>Click to see sample output</summary>

```bash
========================================
grid:                 64x64x64
restart:              no
checkpoint:           no
steps:                100
burn_in_steps:        0
plotgap:              10
F:                    0.01
k:                    0.05
dt:                   2
Du:                   0.2
Dv:                   0.1
noise:                1e-07
output_file_name:
output_type:          catalyst_insitu
overwrite_last_step:  no
catalyst_script_path: catalyst-extract-jpg.py
catalyst_lib_path:    /path/to/paraview/install/lib/catalyst
adios_config:
adios_span:           no
adios_memory_selection: no
process layout:       2x2x1
local grid size:      32x32x64
========================================
(   0.508s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 0
(   3.311s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 1
(   4.418s) [pvbatch.0       ]               main.cpp:431   INFO| 	 Processing sim data using Writer interface @ output step 2
...
```

</details>

---

## Running with Ascent

Ascent is an optional dependency and will allow you to use the power of Ascent, trigger, VTK-m, and more, to create great visualization pipelines and renderings. Below are some examples on ways to use Ascent.

### Step 1: ⚙️ Configure Your Pipeline

> 💡 **Note:** You must copy the `ascent_options.yaml` and the `ascent_actions` file you are using into your run directory. Ascent looks for a file called `ascent_options.yaml` when it runs, if it is not there, it will run a default action. In addition, you can change the actions you have ascent do by changing the name of the actions script in the options file.

Ascent uses a two-file system:

1. **`ascent_options.yaml`**: A controller file that tells Ascent which actions to perform.
2. **Actions File**: A YAML file (e.g., `ascent-extract-png.yaml`) containing the actual visualization and I/O instructions.

To choose which visualization to run, you must edit **`ascent_options.yaml`** and change the `actions_file` key to point to one of the scripts listed below.

#### Available Actions Scripts

| Script                       | Description                                                                                                                                                               |
| :--------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `ascent-extract-png.yaml`    | **(Image Export)** Performs a volume rendering of the **'v'** scalar field and saves the visualization as a series of PNG images.                                         |
| `ascent-multi-pipeline.yaml` | **(Advanced Visualization)** Renders both a semi-transparent volume and a solid clipped surface of the **'u'** field into a single composite PNG image for each timestep. |
| `ascent-save-data.yaml`      | **(Data Export)** Saves the simulation data to an HDF5 file.                                                                                                              |

### Step 2: 🚀 Execute the Simulation

Once you have configured `ascent_options.yaml` to point to your desired actions file, you can run the simulation.

#### ⚠️ Troubleshooting HDF5 Version Errors

If your simulation crashes with an `HDF5 library version mismatched error`, it means your system is loading an older, incompatible HDF5 library. To fix this, you must force the system to load the correct library using the `LD_PRELOAD` environment variable **before** running `mpirun`.

You will need to replace the path with the location of the `libhdf5.so` file from your specific Ascent installation.

```bash
# Example command to fix HDF5 version conflicts
export LD_PRELOAD=/path/to/your/ascent/install/lib/libhdf5.so
```

#### Run Command

```bash
# Navigate to your project's installation directory
cd <path_to_install>

# Create a dedicated directory for the run
mkdir run-ascent
cd run-ascent

# Create symbolic links to the necessary Ascent files
# The options file tells Ascent which actions file to use
ln -s ../configs/ascent_scripts/ascent_options.yaml .

# Link all available action scripts so they can be found
ln -s ../configs/ascent_scripts/ascent-extract-png.yaml .
ln -s ../configs/ascent_scripts/ascent-multi-pipeline.yaml .
ln -s ../configs/ascent_scripts/ascent-save-data.yaml .

# Run the simulation with 4 processes
mpirun -np 4 ../gray-scott --settings-file=../configs/miniapp-settings/settings-ascent.json --logging-level=INFO
```

### Step 3: ✅ Verify the Output

If the simulation starts correctly, your console will display the run parameters, confirming that the `output_type` is `ascent`. Depending on the script you chose, you will find PNG images or `hdf5` files in your run directory.

<details>
<summary>Click to see sample output</summary>

```bash
========================================
grid:                 64x64x64
restart:              no
steps:                100
plotgap:              10
F:                    0.01
k:                    0.05
dt:                   2
Du:                   0.2
Dv:                   0.1
noise:                1e-07
output_file_name:     grayScott-%04ts.vti
output_type:          ascent
catalyst_script_path:
catalyst_lib_path:
process layout:       2x2x1
local grid size:      32x32x64
========================================
```

</details>

---

## Running with Kombyne

Kombyne-lite renders images and exports data in situ. It is not in the Docker image (see [Kombyne](#kombyne) under How to build locally for getting it and for the MPI it needs). The adaptor is `simulation/writerKombyne.cpp`; `docs/in-situ-backends.md` describes the mesh, ghost cells and zero-copy hand-over.

### Step 1: Build with Kombyne

Ascent must be off; Catalyst and ADIOS2 may be on. The shortest build (checked 2026-11-15 from a fresh clone on the workstation, about 10 seconds):

```bash
cd Visualization_Vignettes/Miniapps/gray-scott
cmake -S . -B build/kombyne -DCMAKE_BUILD_TYPE=Release \
  -DVTK_DIR=$HOME/packages/paraview-src/build_6.2.0/install/lib/cmake/paraview-6.2/vtk \
  -DENABLE_KOMBYNELITE=ON \
  -Dkombynelite_DIR=$HOME/packages/kombynelite-v1.5-linux-x86_64/lib/cmake/kombynelite
cmake --build build/kombyne -j
```

Or add `ENABLE_KOMBYNELITE` and `kombynelite_DIR` to your user preset (README, Build). Add `-DGS_PVPYTHON=<pvpython>` to get the Kombyne ghost volume test as well as the render check.

### Step 2: Choose a pipeline

`kombynelite_script_path` in the settings file names the Kombyne YAML script, relative to the run directory. `configs/miniapp-settings/settings-kombyne.json` uses `kombyne-multi-pipeline.yaml`.

| Script | What it writes |
| :--- | :--- |
| `kombyne-extract-png.yaml` | a slice of V through the centre, as PNG images |
| `kombyne-multi-pipeline.yaml` | a slice of U and an isosurface of U, one PNG of each per output step |
| `kombyne-save-data.yaml` | the full grid, one `full_grid.<step>.vtm` per output step with a `full_grid._domains/` directory of pieces |

The scripts fix the pseudocolor `minimum` and `maximum` and place slices between grid planes (3.25, not 3.2), so images match across rank counts. Kombyne Lite has fewer operations than the other backends (no volume rendering, for one), so its images approximate theirs.

### Step 3: Run

```bash
mkdir run-kombyne && cd run-kombyne
cp ../configs/kombyne_scripts/*.yaml ../configs/miniapp-settings/settings-kombyne.json .
OMP_NUM_THREADS=2 KB_TIMERS_ENABLED=true mpirun -np 4 ../build/kombyne/gray-scott --settings-file=settings-kombyne.json
```

This runs a 64^3 grid for 100 steps with output every 10 and takes about 10 seconds. Kombyne creates `extracts/` itself; it holds 20 PNG files (`kombyne_slice_u_ts_*.png`, `kombyne_iso_u_ts_*.png`). The run also writes `timings.000N.txt` per rank (Kombyne's timers, below) and `perf/<run>/` (the miniapp's performance log; the metadata records the backend as `Kombyne-lite unknown`, since the Lite package gives CMake no version). Set `OMP_NUM_THREADS`: without it each rank starts one OpenMP thread per core.

If Kombyne cannot be used, the run stops at start-up with an error and a non-zero exit code: the pipeline file is not set, cannot be read or cannot be loaded, Kombyne does not start, or (stub builds) `libkombyne.so` cannot be loaded. An error that Kombyne returns from a later output step stops the run too. Kombyne-lite 1.5 does not return one when it cannot write an image (it only prints `KB ERROR`), and a pipeline file with no pipelines is valid, so check that the expected files are there.

### Step 4: Check it

From the miniapp directory (`cd ..` from `run-kombyne`):

```bash
ctest --test-dir build/kombyne -R kombyne --no-tests=error --output-on-failure
```

`gs_render_kombyne` (registered when CMake finds Python 3 with NumPy and Pillow) renders an isosurface on 1 and 4 ranks and compares the images; `gs_ghost_volume_kombyne` (registered only when `GS_PVPYTHON` is set, either from a `pvpython` on `PATH` at configure time or from `-DGS_PVPYTHON=<pvpython>` in Step 1) reads the `kombyne-save-data.yaml` export on 1, 2, 4 and 8 ranks and counts cells. `gs_startup_kombyne_failures` checks the errors described in Step 3 (a failed step only in a stub build). Check that the CTest summary lists all three. In a stub build, the image and ghost volume tests are registered only with `-DGS_KOMBYNE_LIBRARY_DIR=<directory with libkombyne.so>`. Kombyne's export writes its ghost mask as `__ghostCells` (1 = real), not `vtkGhostType`, so apply it before measuring anything in ParaView (`docs/in-situ-backends.md`, Kombyne-lite).

<details>
<summary>Sample console output (4 ranks)</summary>

```text
========================================
grid:                 64x64x64
restart:              no
checkpoint:           no
steps:                100
burn_in_steps:        0
plotgap:              10
F:                    0.01
k:                    0.05
dt:                   2
Du:                   0.2
Dv:                   0.1
noise:                1e-07
output_file_name:
output_type:          kombyne
overwrite_last_step:  no
kombynelite_script_path: kombyne-multi-pipeline.yaml
process layout:       2x2x1
local grid size:      32x32x64
========================================
```

</details>

---

## Performance Timers and Visualization

The miniapp's own performance record (run directory, metadata, per-step timers, summary, the
`ENABLE_TIMERS` switch and `scripts/perf_report.py` for tables and plots) is described in the
[Performance section of the README](../README.md#performance). It replaced the per-rank
`writer_timers/*.csv` files and `visualize-performance-metrics.py` in #26. The analysis reader
uses the same logger and writes `reader_timers/steps/rank_*.jsonl`.

The sections below cover the backends' own timing tools.

### Ascent specific Performance Analysis

Ascent has built in timings for filters, we can enable this and visualize where time is being spent in Ascent.

#### How to Enable Ascent Timings

To get detailed performance data, you need to instruct Ascent to generate timing files. This is done by creating or editing an Ascent options file (commonly named `ascent_options.yaml`) in your run directory.

Set the `timings` option to `"true"` as shown below.

`ascent_options.yaml`:

```yaml
runtime:
  type: "ascent"
  vtkm:
    backend: "openmp"
actions_file: "ascent_actions.yaml" # Or your specific actions file
messages: "quiet"
timings: "true" # <-- This is the important flag
```

When you run your `analysis-reader` program with this file present, Ascent will generate one raw text file for each MPI rank. Each file contains a list of internal operations and the time each one took for every timestep.

#### Parsing the Raw Timing Files

The raw text files are not suitable for direct analysis. The `ascent_parse_timings.py` script reads all these files, correctly orders the data by MPI rank, and transposes it into a single, structured JSON file that is organized by operation and timestep.

##### Usage

Navigate to the directory containing the `ascent_filter_times_*.csv` files and run the script:

```bash
python3 ascent_parse_timings.py
```

A filter that did not run in a step is `null` there, not 0. Ascent appends to its files, so remove those of an earlier run first; the script stops if a file holds two runs. Kombyne's `timings.*.txt` files in the same directory are left out, and the script says how many. A file without times stops it.

This will produce a single output file named `ascent_timings_summary.json`. This file is the input for the plotting script.

#### Visualizing the Performance Data

The `ascent_timings_plotter.py` script reads the `ascent_timings_summary.json` file and generates a multi-panel PNG image that provides a comprehensive overview of the performance.

##### Usage

To generate the plot image, run the script and provide the path to the JSON file:

```bash
python3 ascent_timings_plotter.py ascent_timings_summary.json
```

This will save a file named ascent_performance_breakdown.png.

#### Interactive Plotting

To open the plot in an interactive window (in addition to saving the file), use the `--show` flag:

```bash
python3 ascent_timings_plotter.py ascent_timings_summary.json --show
```

### Kombyne specific Performance Analysis

Kombyne has a built-in timing infrastructure that can be used to generate detailed performance data. This document outlines how to enable these timers and use the provided script to visualize where time is being spent during a simulation.

#### How to Enable Kombyne Timings

To get performance data, export the following to your environment before execution:

```bash
export KB_TIMERS_ENABLED=true   # Kombyne-lite's timers (default false; see its docs, "Environment variables")
```

When enabled, Kombyne will generate one `timings.####.txt` file for each MPI rank in your run directory. Each file contains a detailed, hierarchical breakdown of internal operations and the time each one took.

`KB_TIMERS_FILENAME` sets the output name, and `KB_TIMERS_PROGRESSIVE` (default true) writes the timers as the run goes.

#### Visualizing the Performance Data

The `kombyne_timings_plotter.py` script is an all-in-one tool that parses all raw `timings.*.txt` files, aggregates the total time spent in each operation across all ranks, and generates a sunburst plot summarizing the results. Ascent's timing files in the same directory are left out.

##### Dependencies

Before running the script, you need to ensure you have the required Python packages installed. This script relies on `pandas` for data manipulation and `plotly` for plotting. To export the plot as a PDF, `kaleido` is also required. You can install all of them with the following command:

```bash
pip install --user pandas plotly "kaleido==0.1.*"
```

> **Note:** that specific version of Kaleido is the one compatible with recent Plotly versions.

##### Usage

Navigate to the directory containing the `timings.*.txt` files and run the script:

```bash
python3 kombyne_timings_plotter.py   # from the miniapp's scripts/ directory
```

This will process all timing files and save a PDF file named `kombyne_sunburst_performance.pdf`. Each ring is one level of nested timers, and a timer's time includes that of the timers inside it. Times are summed over all ranks and calls.

## Configuring the Gray-Scott Simulation

All simulation behavior, from the chemical reaction-diffusion model to data I/O and checkpointing, is controlled via a JSON settings file (e.g., `settings-vtk-pvti.json`).

### Simulation Parameters

The parameters are organized into three main groups:

#### Core Gray-Scott Parameters

These parameters control the reaction-diffusion model itself. Small changes here can dramatically alter the resulting patterns.

| Key     | Description                                                                                            |
| :------ | :----------------------------------------------------------------------------------------------------- |
| `L`     | The size of the global simulation grid, creating an **L x L x L** cube.                                |
| `Du`    | The diffusion coefficient for chemical **U**.                                                          |
| `Dv`    | The diffusion coefficient for chemical **V**.                                                          |
| `F`     | The **feed rate** of chemical **U**.                                                                   |
| `k`     | The **kill rate** of chemical **V**.                                                                   |
| `dt`    | The duration of each **timestep**.                                                                     |
| `noise` | Amplitude of the random **noise** added to U at every step (not only at the start). The value at each point and step depends only on `seed`, the step and the global position. |

> **Note:** The decomposition of the grid across processes is determined automatically by `MPI_Dims_create`.

#### I/O & In-Situ Parameters

These control the simulation's execution length and how data is saved or processed live.

| Key                       | Description                                                                                                                                                                              |
| :------------------------ | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `steps`                   | The total number of timesteps to simulate.                                                                                                                                               |
| `plotgap`                 | How often to save output (e.g., a value of 10 saves data every 10 steps).                                                                                                                |
| `burn_in_steps`           | The number of simulation steps to run before starting any visualization or output.                                                                                                       |
| `output_file_name`        | A template for the output filename, ending in `.vti`, `.vtpd`, or `.bp`.                                                                                                                 |
| `output_type`             | The output mode: `pvti`, `catalyst_io`, `catalyst_insitu`, `adios`, `ascent`, or `kombyne`.                                                                                              |
| `overwrite_last_step`     | **(All Backends)** Set to `true` to overwrite the previous output file at each step. This ensures only the most recent data exists on disk, useful for storage-constrained environments. |
| `catalyst_script_path`    | **(Catalyst Only)** The absolute path to the Python Catalyst pipeline script.                                                                                                            |
| `catalyst_lib_path`       | **(Catalyst Only)** The absolute path to your Catalyst library installation.                                                                                                             |
| `kombynelite_script_path` | **(Kombyne Only)** The path to the Kombyne Lite Python script.                                                                                                                           |
| `adios_config`            | **(ADIOS Only)** The path to the ADIOS2 XML configuration file.                                                                                                                          |
| `adios_span`              | **(ADIOS Only)** A boolean to enable ADIOS span functionality for in-transit processing.                                                                                                 |
| `adios_memory_selection`  | **(ADIOS Only)** A boolean to enable ADIOS memory selection.                                                                                                                             |

#### Checkpointing Parameters (Requires ADIOS)

Use these parameters to save and restart a simulation from a specific state.

| Key                 | Description                                                             |
| :------------------ | :---------------------------------------------------------------------- |
| `checkpoint`        | Set to `true` to enable saving checkpoint files.                        |
| `checkpoint_freq`   | How often (in steps) to save a checkpoint.                              |
| `checkpoint_output` | The filename for the output checkpoint file (e.g., `gs_checkpoint.bp`). |
| `restart`           | Set to `true` to restart the simulation from a checkpoint.              |
| `restart_input`     | The name of the checkpoint file to read from when restarting.           |

### ✨ Example Parameter Sets

Five parameter sets and the patterns they produce. `Du` and `Dv` are the
diffusion rates of the two chemicals, `F` the feed rate and `k` the kill rate.

| Pattern                 | Du  | Dv  | F    | k      | Preview                                                          |
| :---------------------- | --: | --: | ---: | -----: | :--------------------------------------------------------------: |
| Mitosis-like            | 0.2 | 0.1 | 0.02 | 0.048  | ![Mitosis-like Gray-Scott pattern](../img/example1.jpg?raw=true)    |
| Worms and loops         | 0.2 | 0.1 | 0.03 | 0.0545 | ![Worms and loops Gray-Scott pattern](../img/example2.jpg?raw=true) |
| Labyrinthine structures | 0.2 | 0.1 | 0.03 | 0.06   | ![Labyrinthine Gray-Scott pattern](../img/example3.jpg?raw=true)    |
| Spotted                 | 0.2 | 0.1 | 0.01 | 0.05   | ![Spotted Gray-Scott pattern](../img/example4.jpg?raw=true)         |
| Coral growth            | 0.2 | 0.1 | 0.02 | 0.06   | ![Coral growth Gray-Scott pattern](../img/example5.jpg?raw=true)    |
