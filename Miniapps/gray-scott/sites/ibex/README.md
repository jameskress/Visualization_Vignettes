# IBEX specific notes

## Vignette build (#182)

Since 7 Dec 2026, `paraview/6.2.1-gnu-mesa` loads the 2026.12 build
(`/sw/vis2/ibex-rl9-gpu.2026.12`). It's shared, has Viskores on (64-bit
IDs, TBB and OpenMP) and ships ADIOS2 2.12.1, like the Shaheen module. So
Ibex now needs what Shaheen needs (`sites/shaheen/README.md`, "Vignette
builds"): one binary per backend, and the Catalyst one linked against
ParaView's own ADIOS2.

| Build | Links | Run environment | Harness variables |
|---|---|---|---|
| Catalyst | site ParaView 2026.12 (Catalyst, VTK) and its ADIOS2 2.12.1 | `MODULES.sh` loads `paraview/6.2.1-gnu-mesa` and checks that it's 2026.12 | `GS_BIN_CATALYST`, `GS_CATALYST_LIB_PATH` (also `CATALYST_LIB`), `GS_PVBATCH` |
| Ascent and `analysis-reader` | Ascent 0.9.6 (mesh-index patch) with its own Viskores; ADIOS2 52de5a205 without the arena; a minimal VTK with Viskores off (`deps/vtk-pv621-noviskores`, built from the module's VTK source) | `MODULES.sh` loads Open MPI and GCC 13, no ParaView | `GS_BIN_ASCENT` |

Build them with `build-vtk-noviskores.sh` (an sbatch job, once), then
`build-gs-catalyst.sh` and `build-gs-ascent.sh`, and copy
`MODULES-catalyst.sh` and `MODULES-ascent.sh` into the installs as
`MODULES.sh`. The paths in them are the 8 Dec builds; change them for
yours. The 8 Dec 2026 installs are `install-pv202612-catalyst` and
`install-pv202612-ascent` in `/ibex/user/kressjm/vv-gs-builds/b33ee2b9/`,
built from master after #240 (PVTI pieces hold owned cells only; gs02
checks that layout). Each passed an 8-rank smoke job with a clean exit.

- **Older builds:** the same two installs under `ee3dff5d/` predate #240, so gs02 fails on them. `ee3dff5d/install` was built against the 2026.11 static ParaView and is left as it was. Don't run its Catalyst path with the current module: its 2026.11 `libcatalyst-paraview.so` next to the 2026.12 libraries aborts in protobuf (`CHECK failed: GeneratedDatabase()->Add`).
- **Ascent build without the ParaView module:** its VTK config defines the `viskores::` targets, and Ascent's config then can't complete (`viskores::rendering` not found).
- **PYTHONPATH:** the 2026.12 module puts ParaView's `site-packages` there itself, so the `_paraview.zip` / `_vtk.zip` workaround of the static build is gone.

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
