# IBEX specific notes

## Vignette build (#182)

The site ParaView, `paraview/6.2.1-gnu-mesa`, is shared and has Viskores on
(64-bit IDs, TBB and OpenMP), like the Shaheen module. So Ibex needs what
Shaheen needs (`sites/shaheen/README.md`, "Vignette builds"): one binary per
backend, and the Catalyst one linked against the ADIOS2 that ParaView uses.

| Build | Links | Run environment | Harness variables |
|---|---|---|---|
| Catalyst | the site ParaView 6.2.1 of `/sw/vis2/ibex-rl9-gpu.2026.12.4`, its Catalyst 2.1.0 and the ADIOS2 2.13.0 it uses | `MODULES.sh` loads that ParaView | `GS_BIN_CATALYST`, `GS_CATALYST_LIB_PATH` (also `CATALYST_LIB`), `GS_PVBATCH` |
| Ascent and `analysis-reader` | Ascent 0.9.6 (mesh-index patch) with its own Viskores; ADIOS2 52de5a205 without the arena; a minimal VTK with Viskores off (`deps/vtk-pv621-noviskores`, built from the VTK source of the 2026.12 module) | `MODULES.sh` loads Open MPI and GCC 13, no ParaView | `GS_BIN_ASCENT` |

Catalyst build: `build-gs-catalyst.sh <new prefix>`. Ascent build:
`build-gs-ascent.sh <new prefix>`. Both run on a login node and build the
checkout they are in, and each install gets its `MODULES.sh`. The Ascent build
uses the libraries in `/ibex/user/kressjm/vv-gs-builds/deps`; its minimal VTK
is from `build-vtk-noviskores.sh` (an sbatch job, run once).

The installs that the two `MODULES-*.sh` files here name are
`/ibex/user/kressjm/vv-gs-builds/catalyst-pv2026.12.4` and
`/ibex/user/kressjm/vv-gs-builds/ascent-0.9.6` (both 30 Dec 2026). A vignette
fails when its gray-scott was built from other source than the checkout's
([the build check](../../../../In_Situ_Vignettes/README.md#the-gray-scott-in-situ-vignettes-gsnn)),
so once that source has changed, build your own.

- **The site rebuilds its ParaView under the same version.** The default module was 2026.12 on 7 Dec 2026, 2026.12.4 on 28 Dec and 2026.12.5 on 29 Dec. A binary runs only with the build it was linked to, so `MODULES-catalyst.sh` names one build and loads that one, whatever the default is. To move to a newer build, change `_vis2` there and build into the prefix that the file then names, `catalyst-pv<build>` in `/ibex/user/kressjm/vv-gs-builds/`. 2026.12 also has no NumPy, which a Catalyst script may want.
- **The Ascent build's Open MPI and GCC are in the GPU nodes' module tree** (`/sw/rl9g/modulefiles`). CPU nodes and the CPU login node do not list it, so `MODULES-ascent.sh` and the build scripts add it with `module use`.
- **Older builds:** `install-pv202612-catalyst` and `install-pv202612-ascent`, in `b33ee2b9/` (8 Dec 2026) and `ee3dff5d/` under `/ibex/user/kressjm/vv-gs-builds`, are of older source, so the build check fails their runs. `ee3dff5d/install` was built against the 2026.11 static ParaView and is left as it was. Don't run its Catalyst path with another module: its 2026.11 `libcatalyst-paraview.so` next to the 2026.12 libraries aborts in protobuf (`CHECK failed: GeneratedDatabase()->Add`).
- **Ascent build without the ParaView module:** its VTK config defines the `viskores::` targets, and Ascent's config then can't complete (`viskores::rendering` not found).
- **PYTHONPATH:** the module puts ParaView's `site-packages` there itself, so the `_paraview.zip` / `_vtk.zip` workaround of the static build is gone.

## AdiosCatalyst (#224)

v0.2 with the site stack `ibex-rl9-gpu.2026.12.4`: Catalyst 2.1.0, ADIOS2
2.13.0 and a ParaView 6.2.1 built against both (system GCC 11.4, Open MPI
4.1.4). Checked on 28 Dec 2026 on one node (ghost volume test) and on two
(the job script below).

```bash
S=/sw/vis2/ibex-rl9-gpu.2026.12.4
module use $S/modules
module load cmake/3.28.4/gnu-11.3.1 paraview/6.2.1-gnu-mesa catalyst/2.1.0 adios2/2.13.0
sites/build-adioscatalyst.sh <source dir> <install>   # catalyst_DIR, ADIOS2_DIR: from the modules
```

Configure the miniapp in the same environment with `-Dcatalyst_DIR=$catalyst_DIR
-DADIOS2_DIR=$ADIOS2_DIR -DVTK_DIR=$EBROOTPARAVIEW/lib/cmake/paraview-6.2/vtk` and
`-DTBB_DIR=$S/tbb-2021.13.1/install/lib/cmake/TBB`. Without `TBB_DIR` it links
the system's older `libtbb.so.2` beside the stack's. Load ParaView before
Catalyst.

Run both programs on two nodes, from `Miniapps/gray-scott`:

```bash
GS_EXE=<build>/gray-scott ADIOSCATALYST_DIR=<install> sbatch sites/ibex/run-adioscatalyst.sbat
```

Between nodes SST uses UCX. AdiosReplay then ends with one "UCX Error closing
Writer Rank ... endpoint" line per simulation rank, after the last step: all
images are written and it exits with 0. Settings and options:
[in situ backends](../../docs/in-situ-backends.md).

## Building software to run gray-scott

System openmpi does not include the mpi_cxx that is needed for kombyne.


### Building openmpi
module load ucx/1.13.1/gnu11.2.1
./configure --prefix=/ibex/scratch/kressjm/Visualization_Vignettes/software/openmpi-4.1.4-cxx \
            --enable-mpi-cxx \
            --with-slurm \
            --with-pmix=internal \
            --with-libevent=internal \
            --with-hwloc=internal \
            --with-ucx=/sw/rl9c/ucx/1.13.1/rl9_gnu11.2.1
make -j install
export PATH=/ibex/user/kressjm/Visualization_Vignettes/software/openmpi-4.1.4-cxx/bin:$PATH
export LD_LIBRARY_PATH=/ibex/user/kressjm/Visualization_Vignettes/software/openmpi-4.1.4-cxx/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
module load cmake/3.28.4/gnu-11.3.1


### ParaView
git clone --recursive https://gitlab.kitware.com/paraview/paraview-superbuild.git
cd paraview-superbuild
git checkout v6.0.0
cd ..
mkdir paraview-build
cd paraview-build
ccmake -DCMAKE_BUILD_TYPE=RelWithDebInfo -DUSE_SYSTEM_mpi=ON -DUSE_SYSTEM_python3=ON -DENABLE_catalyst=ON -DENABLE_mpi=ON -DENABLE_netcdf=ON -DENABLE_hdf5=ON -DENABLE_python3=ON -DENABLE_openmp=ON  ../paraview-superbuild
make -j

### Ascent
git clone --recursive https://github.com/alpine-dav/ascent.git
cd ascent
env prefix=build env enable_mpi=ON enable_openmp=ON  ./scripts/build_ascent/build_ascent.sh

### ADIOS
git clone [https://github.com/ornladios/ADIOS2.git
mkdir adios2-build
cd adios2-build
cmake ../ADIOS2/ -DADIOS2_USE_MPI=ON -DADIOS2_BUILD_EXAMPLES=ON -DCMAKE_INSTALL_PREFIX=../adios2-install
make -j install
