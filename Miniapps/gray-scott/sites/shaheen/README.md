# Stack (since 17 Nov 2026)

Builds and runs here use one stack; `config.bash` and `MODULES.sh` point at it:

- ParaView 6.2.1 (Catalyst 2.0), our own superbuild, since 29 Nov 2026 with our patch `patches/paraview-6.2.1-blocksort.patch` in `software/paraview-6.2.1-gcc13-blocksort-build` (see "ParaView"; from 17 to 29 Nov the same build without it, `software/paraview-6.2.1-gcc13-build`, script `software/build-paraview-6.2.1-gcc13.sh`, the same options as the 6.0.1 build, Viskores off). Not the `paraview/6.2.1-egl` module: its VTK carries its own Viskores (64-bit IDs, TBB), which shares symbols with Ascent 0.9.6's Viskores (32-bit IDs) in the reader and breaks the build. Before 17 Nov the Catalyst numbers came from the 6.0.1 superbuild in `software/paraview-build`, so they are not comparable with later runs.
- GCC 13.3.1 (`gcc-native/13.2`, the same compiler as the center's 6.2.1 module) and cray-mpich 8.1.32. Build on login5, which has the limits for long builds.
- ADIOS2 `release_213` at 8d7270164, built with GCC 13 as a minimal transport build: MPI, SST and BP5, with curl, HDF5, OpenSSL and the compressors off. A ParaView superbuild bundles its own curl and HDF5. An ADIOS2 built against the system curl and OpenSSL shares the `libcurl.so.4` soname with ParaView's copy and binds to it at run time; that was the suspected cause of a crash at exit after `catalyst_finalize` with the module (under test). Build script: `software/build-adios2-r213-8d7270164-gcc13.sh`.
- Ascent 0.9.6 (Conduit 0.9.9, Viskores, 32-bit IDs), built with GCC 13 and our patch `patches/ascent-0.9.6-local-mesh-index.patch` (see "Building Ascent": without it inline Ascent at 64 ranks per node runs out of memory above about 150,000 ranks). Its build script brings HDF5 2.0.0 (`libhdf5.so.320`), while ParaView ships HDF5 1.14 (`libhdf5.so.310`). So a reader with Catalyst loaded holds both, with the same function names; with Ascent 0.9.5 both were `.310` and one copy loaded. It is the first suspect for any HDF5 error or crash at exit in a Catalyst run (under test, 17 Nov 2026).
- Darshan is still the GCC 12.3 build in `software/darshan-3.4.7-install`; it is only preloaded for `--telemetry`. `build-darshan.sh` now installs to `darshan-3.4.7-gcc<major>-install` and refuses to overwrite, so a GCC 13 rebuild cannot replace the install earlier telemetry ran with; pass the new prefix with `--darshan-prefix`.
- `generate_experiments.py --bin-path` must be a Gray-Scott build against the same ParaView as `CATALYST_LIB_PATH`; the settings check refuses a results directory whose runs used another Catalyst.
- Every component is built by a script here (`build-ascent.sh`, `build-adios2.sh`, `build-paraview.sh`, `build-gray-scott.sh`, `build-darshan.sh`) that checks the compiler and writes `build-provenance.json` into its install ("Build provenance"). The installs above were made before these scripts, by the `software/build-*.sh` scripts named here; they have no `build-provenance.json` yet.

Paper 1 Catalyst jobs generated from this tree also use this 6.2.1 build. Reproducing the published Paper 1 runs needs the older trees and the 6.0.1 superbuild.

# Running with Catalyst on a workq node: set the OSMesa window first

The Catalyst implementation in `software/paraview-build` (6.0.1, used until 17 Nov 2026) is an EGL build. The generator's jobs still set the OSMesa window below with the 6.2.1 superbuild, so the render path matches the earlier runs. On a
`workq` node, which has no GPU, its EGL window creation falls into the system
Mesa (`libEGL_mesa` / `libgallium`) and segfaults in `_glapi_add_dispatch` at
the first render, on a handful of ranks, before any image is written (21 Oct
2026, core backtrace). The superbuild also carries OSMesa, so tell VTK to use
its own offscreen window and EGL is never touched:

```bash
export VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow
# OSPRay (used by the Paper 2 Catalyst scripts) loads its modules from here:
export LD_LIBRARY_PATH=/scratch/kressjm/Visualization_Vignettes/software/paraview-6.2.1-gcc13-blocksort-build/install/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
srun ... ./gray-scott --settings-file=settings.json
```

The simulation alone (`output_type: none`) is unaffected; only the Catalyst
render path needs it. A 256^3 run on one node (64 ranks x 3 threads) with a
JPG every 10 steps is the HPC Saudi 2026 live demo.

# Running ctest

Run the tests in a one-node job, not on a login node. `MPIEXEC_EXECUTABLE`
is `srun` here, and the render and ghost-volume checks take its
`MPIEXEC_NUMPROC_FLAG` (`-n`) from CMake (#139). Two things the job needs:

- the OSMesa window, as above, or the render check's default EGL window fails;
- Python packages for the checks: the tests use `/usr/bin/python3.11` with
  numpy, Pillow and h5py from the user site, but `~/.local` on a compute
  node is `/scratch/<user>/.local`, not the login node's. Install them there,
  or point `PYTHONUSERBASE` at a copy of the login node's user site.

```bash
#SBATCH --nodes=1
source sites/shaheen/MODULES.sh
export VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow GALLIUM_DRIVER=llvmpipe
# Once, from a login node: copy the login node's user site where jobs see it.
#   mkdir -p /scratch/$USER/pyuser/lib/python3.11
#   cp -a ~/.local/lib/python3.11/site-packages /scratch/$USER/pyuser/lib/python3.11/
export PYTHONUSERBASE=/scratch/$USER/pyuser
unset DISPLAY
cd build && ctest --output-on-failure
```

A build configured with `GS_ADIOSCATALYST_DIR` also runs
`gs_ghost_volume_adioscatalyst`, which starts the simulation and AdiosReplay
as two `srun` steps that must run at the same time. Steps in one job do not
share CPUs or memory unless asked, so the second can wait for the first and
the SST rendezvous never happens. Configure that build with
`-DGS_TEST_MPIEXEC_PREFLAGS=--overlap`, which every test's `srun` gets.

All 17 tests passed this way on 22 Nov 2026 (ParaView 6.2.1 superbuild dev
tree, 1 to 4 ranks).

# AdiosCatalyst (#224)

v0.2 with the site stack `shaheen3.2026.12.3`: Catalyst 2.1.0, ADIOS2 2.13.0
and a ParaView 6.2.1 built against both. This is not the Paper 2 stack in
`config.bash`, whose ParaView has Catalyst 2.0. Checked on 28 Dec 2026 on
one node (ghost volume test) and on two (the job script below).

```bash
S=/sw/vis2/shaheen3.2026.12.3
source sites/shaheen/MODULES.sh
module use $S/modules
module load paraview/6.2.1-mesa catalyst/2.1.0 adios2/2.13.0
# The ParaView module's own pkg-config hides the system's, and cc then fails
# with "Package 'xpmem' not found":
export PKG_CONFIG_PATH=$PKG_CONFIG_PATH:/usr/lib64/pkgconfig
CC=cc CXX=CC sites/build-adioscatalyst.sh <source dir> <install>
```

`git` on login5 refuses https: clone AdiosCatalyst at tag v0.2 elsewhere and
copy the checkout, `.git` included, to `<source dir>`. The miniapp's
nlohmann_json needs the same (`-DFETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON=<copy>`).
Configure the miniapp in the same environment with `-DCMAKE_C_COMPILER=cc
-DCMAKE_CXX_COMPILER=CC -Dcatalyst_DIR=$catalyst_DIR -DADIOS2_DIR=$ADIOS2_DIR
-DVTK_DIR=$PARAVIEW_DIR/lib/cmake/paraview-6.2/vtk
-DTBB_DIR=$S/tbb-2021.13.1/install/lib/cmake/TBB
-DViskores_DIR=$S/viskores-1.2.0/install/lib/cmake/viskores-1.2`.

Run both programs on two nodes, from `Miniapps/gray-scott` (in `workq`: `debug`
allows one node per user, so a two-node job there never starts):

```bash
GS_EXE=<build>/gray-scott ADIOSCATALYST_DIR=<install> sbatch sites/shaheen/run-adioscatalyst.sbat
```

SST uses RDMA between the nodes; `SstVerbose=2` in the environment prints the
transport it selects. Settings and options:
[in situ backends](../../docs/in-situ-backends.md).

# Building Ascent
Ascent 0.9.6 from its tag, with our two patches, in Release (`build_ascent.sh`
defaults to Debug), GCC 13, MPI, OpenMP and 32-bit IDs, with
`build-ascent.sh`. Build on login5. Ascent did not pass the `cc` and `CC`
compiler wrappers to all of its sub builds, hence `CC`/`CXX` and a host
config with the C++17 and filesystem flags, which the script writes.

```bash
# everything: Ascent with Conduit 0.9.9, Viskores 1.2 and the rest
ssh login5 "setsid nohup <repo>/Miniapps/gray-scott/sites/shaheen/build-ascent.sh \
    <software>/ascent-0.9.6-gcc13-install > <software>/build-ascent.log 2>&1 &"
# Ascent only, reusing an install's dependencies
build-ascent.sh <software>/ascent-0.9.6-gcc13-<name>-install --reuse-deps <software>/ascent-0.9.6-gcc13-install
```

The script loads the environment with `module swap` (MODULES.sh), checks
the compiler before it configures, checks every object it installed, and
writes `build-provenance.json` into each install directory it made
("Build provenance" below). Do not build Ascent by hand with
`module load PrgEnv-gnu`: on a login node PrgEnv-cray is loaded, the load
fails with a module conflict, the script goes on, and CCE builds the whole
of Ascent. That happened on 23 Nov 2026.

`build_ascent.sh` skips any dependency whose install directory already
exists, so to rebuild only Ascent, point `install_dir` at a directory that
links the existing dependency installs (`conduit-v0.9.9`, `viskores-1.2.0`
and so on) and has no `ascent-checkout`, and use a new `prefix`: an old
build tree keeps its cached install prefix and would install over the
previous Ascent.

**The mesh-index patch** (`patches/ascent-0.9.6-local-mesh-index.patch`, 23 Nov 2026).
On every `Execute()`, Ascent's `AddPublishedMeshInfo()` calls Conduit's
MPI `generate_index`. That gathers every rank's mesh index schema to every
rank, as JSON (about 3.3 KB per rank here), and parses all of them, so each
rank briefly holds about 34 KB per rank in the job. Nothing in a run uses
the result; it only feeds `ascent.info()`, the `save_info` action and the
web interface. Inline Ascent at 64 ranks per node peaked at 1.0 GB per rank
with 16,384 ranks, 2.7 GB with 65,536, 6.95 GB with 196,608 (the job was
killed) and 7.9 GB with 212,992, where the nodes ran out of memory at the
first render. The patch builds the index from the rank's own domain with
the global domain count, which is the same index when every rank publishes
the same mesh, as Gray-Scott does. At 32,768 ranks (256 nodes, 128 ranks
per node, 64^3 cells per rank, inline volume) it took the mean peak RSS
per rank from 1410 to 515 MB and the time per rendered step from 1.30 to
0.51 s; 4096 ranks: 188 to 164 ms. Frames are bit-identical at 512, 4096
and 32,768 ranks. Ascent and Conduit `develop` still have the gather
(checked 23 Nov 2026). Ascent timings from the patched build are not
comparable with earlier ones.

**The image-times patch** (`patches/ascent-0.9.6-image-times.patch`,
28 Dec 2026, #255). Ascent encodes and saves an image inside the filter that
renders it, so its own `timings` cannot tell the two apart. The patch times
both steps in Ascent's PNG encoder, which saves the images of scenes (slices,
contours and volumes), its BabelFlow compositing filter's, which no run here
uses, and Rover's x-ray images (PNG output that Ascent 0.9.6
itself refuses as "currently broken"). It does not time the Devil Ray extracts
(`dray_pseudocolor`, `dray_3slice`, `dray_volume`), which have an encoder of
their own and which no run here uses; a step with such an image has an empty
`png_write`. With the
environment variable `ASCENT_IMAGE_TIMES` set to a file name, each saved
image appends one line to that file: seconds to encode, seconds to write,
bytes, file name. Only the rank that saves the images writes, which is rank
0. Without the variable nothing is written. The generator sets it for every
Ascent render run but Paper 1's, and the reduction writes
`<id>_ascent.csv` (`ascent_timers.py`). An Ascent without the patch ignores
the variable; its steps then have an empty `png_write`, never 0. So does a step
this job never reached whose image an earlier job left in `data/`, and a step
with an image that is not the size Ascent wrote (its PNG library does not
report a failed write). The two
patches touch different files and apply in either order. Installs made before
28 Dec 2026 do not have this one.

**Conduit with our patch** (`patches/conduit-0.9.9-write-mesh-local-index.patch`,
29 Nov 2026). Conduit's MPI `relay::io::blueprint::write_mesh`, which
Ascent's `relay` extract calls for the `ascent_data` runs, has the same
gather in a second place: every rank all-gathers every rank's Blueprint
index schema, plus every rank's domain count to choose the rank that writes
the root file. At 2048 nodes (131,072 ranks) that took each rank's peak to
4.85 GB and the busiest node to 319 of its 361 GiB; at 3072 and 3328 nodes
the strong `ascent_data` runs were killed out of memory. The patch hashes
each rank's local index and compares the hashes with one `MPI_Allreduce`:
if every rank built the same index (Gray-Scott), the writer uses its own;
if any differs, the original gather runs. The root-file writer comes from
an `MPI_Allreduce(MPI_MIN)`. Output is identical (`h5diff` 0 differences, the
same `h5dump`, at 64, 512 and 2048 nodes); at 2048 nodes the peak per rank
went from 4,852 to 273 MB and each Blueprint write from 34 to 8 s. Conduit
`develop` still has the gather (checked 29 Nov 2026). Build Conduit 0.9.9
from its release tarball with the patch, then Ascent against it, as above:

```bash
curl -sSLO https://github.com/LLNL/conduit/releases/download/v0.9.9/conduit-v0.9.9-src-with-blt.tar.gz
tar -xzf conduit-v0.9.9-src-with-blt.tar.gz   # sha256 53cb6258de9b846ccc5a05205db36e88209fe45c5b786a1f0c0ae63a4302148b
(cd conduit-v0.9.9 && patch -p1 < <repo>/Miniapps/gray-scott/sites/shaheen/patches/conduit-0.9.9-write-mesh-local-index.patch)
# Build it into <install dir>/conduit-v0.9.9 (build_ascent.sh's Conduit
# options: Release, MPI and OpenMP on, 32-bit IDs), link the other
# dependency installs into <install dir>, and run build_ascent.sh as above.
```

The sweep's Ascent and Conduit since 29 Nov 2026 are this build
(`/scratch/kressjm/vv-conduit-gather/install`, `PROVENANCE.txt` there; the
sweep's binaries reach them through the `conduit-v0.9.9` and
`ascent-checkout` links named in their `RPATH`). Ascent data timings from
before the patch are not comparable with later ones.

# ADIOS2
The current build is the one in Stack above (release_213 at 8d7270164, minimal
options); do not rebuild with default options, which turn on HDF5 and curl.

History: 2.12 or newer was needed for in transit runs. With 2.11, SST over RDMA on Shaheen III hung or performed
inconsistently, and the WAN, MPI and UCX data planes crashed on Slingshot.
With 2.12.0, SST over the MPI data plane ran consistently in the Paper 2
tests. SST over RDMA with 2.12.0 completed a 1,024 + 32 node Catalyst run
(#79), with the shutdown bounded by #75. #72 compares the two at scale.

# Kombyne
Kombyne-lite does not run on Shaheen III. Its prebuilt archive calls Open
MPI symbols directly and fails to link against Cray MPICH (`undefined
reference to 'ompi_mpi_int'`), which is why `config.bash` keeps
`ENABLE_KOMBYNELITE=OFF`. It failed for the 2026 WOIV paper and again for
the #71 recheck (8 Nov 2026). Every Kombyne run so far was on Ibex with an
Open MPI built with C++ bindings (`sites/ibex/README.md`): the paper's
Kombyne jobs on 32 nodes (1,024 ranks, the footnote in
`2026-WOIV-scripts/plot_performance.py`), and the #71 recheck at 1024^3 on
64 ranks. Running Kombyne at scale here needs a build of the full Kombyne
from source against Cray MPICH. `ENABLE_KOMBYNE_STUB` (build and run guide,
Kombyne) is the option meant for such a library. Here only its build and its
stops on errors are tested (30 Dec 2026, two nodes), without a real Kombyne,
and `generate_experiments.py` does not count a stub build, recorded as
`kombynestub`, as having Kombyne.

So Paper 1 on Shaheen has no Kombyne points. `generate_experiments.py`
reads the backend list that `gray-scott` records at build time
(`pvti,catalyst,...,kombynelite`, the run metadata's `enabled_backends`)
from the binary in `--bin-path`, and writes Paper 1's two Kombyne jobs only
when `kombynelite` is in it (`--kombyne auto`, the default; it prints what
it found). `--kombyne on` (or `--with-kombyne`) requires Kombyne and stops
if the build lacks it; `--kombyne off` never writes the jobs. A binary built
before the backend list was recorded counts as having no Kombyne; one that
cannot be read stops the generator (unknown is not "no Kombyne"), unless
`--kombyne off` is given. When the
jobs are not written, the generator deletes
`paper1_func_N0064_inline_kombyne_data.sbat` and `_render.sbat` from
`--output-dir` if an earlier generation left them. `orchestrate.py --backend kombyne`
then says it finds no Kombyne runs (and where they come from) and submits
nothing. Any selection that matches no run does the same rather than send
out the initialisations alone, which the type and backend filters let
through (`--mode init` and `--paper init` still submit them; `--clean`
without `--submit` still cleans).

Before #165 the generator always wrote those two jobs. With a build without
Kombyne every rank stopped at start-up with
`Invalid output_type: kombyne` (srun then reports the remaining tasks as
`Killed`; it is not an out-of-memory kill).

# ParaView
**The patch** (`patches/paraview-6.2.1-blocksort.patch`, 29 Nov 2026). For
translucent geometry and volumes ParaView composites the ranks' images in
depth order, and each frame every rank computes that order with VTK's
`vtkBlockSortHelper::Sort` (from `vtkOrderedCompositingHelper`). In VTK
9.5 / ParaView 6.2.1 that sort is a brute force loop, O(P^3) in the number
of ranks P: 0.4 s per frame at 1,024 ranks, 50 s at 4,096, about 40 min at
16,384, so every inline Catalyst volume run from 256 nodes timed out. The
in transit volume readers (8 ranks per staging node) paid 0.15 s per step
at 512 reader ranks and 1.1 to 5.4 s at 1,024 to 1,664, up to 73% of
Catalyst's time per step (IceT pass minus render minus composite in the
runs' `_catalyst.csv`). The patch replaces it, in one header with no ABI
change, with a sort that gives the same order and, on the brick
decompositions measured, runs in about O(P log P) time (not a bound for
every layout; see the cost note below): candidate pairs from a uniform grid, the unchanged comparison on those only, and
Kahn's algorithm with a min-heap on input position (the original stays as
`SortBruteForce`; `VTK_BLOCKSORT_BRUTE_FORCE=1` selects it and
`VTK_BLOCKSORT_VERIFY=1` also runs it on the same input and prints whether
both put the same input entries in the same places, for testing). The same
order means the same images: byte-identical PNGs at 1,024 and 4,096 ranks,
and the 16,384-rank frame matches the stock sweep run's. At 4,096 ranks the
sort went from 50.5 to 0.08 s per frame. Those speeds are measured on brick
decompositions, not guaranteed: the cost is the pairs visited in the grid
cells, rejected ones included, and very uneven box sizes or a far outlier
can put many boxes in one cell. VTK master still has the brute force loop
(checked 28 Nov 2026).

Two versions are kept, each with the install built from it:
- `patches/paraview-6.2.1-blocksort-v1.patch` (sha256 `31c26196...b911`,
  29 Nov 2026) built `software/paraview-6.2.1-gcc13-blocksort-build`, the
  install the sweep uses.
- `patches/paraview-6.2.1-blocksort.patch` is version 2 (sha256
  `2ad289ac...265b`), after review on #203. It built
  `software/paraview-6.2.1-gcc13-blocksort2-build` with `build-paraview.sh`
  (below), so that install has a `build-provenance.json`.

Version 2 gives the same order as v1 on the sweep's layouts (verified in
place at 1,024 and 4,096 ranks, byte-identical images). It closes edge cases
v1 got wrong:
- a box whose squared diagonal overflows (an undefined float-to-integer
  conversion in v1) or is zero or subnormal (v1 could miss a real blocker)
  is now paired with every other box;
- candidate pairs are evaluated as they are found, and only the "in front
  of" edges are kept, capped at 32 P + 1024. Above the cap it falls back to
  `SortBruteForce`. In v1, 16,384 identical boxes stored about 134 million
  pairs (1 GiB) per rank first. Many invalid boxes (empty ranks) do not
  count toward the cap;
- verify mode compares input positions, not bounds. Over the cap it runs
  and times only the fallback, so the reference sort is not run twice;
- each sort is one vtkLogger scope, `vtkBlockSortHelper::Sort`, at the
  verbosity of `PARAVIEW_LOG_RENDERING_VERBOSITY`. `OFF` disables it, and
  unset means `TRACE`, which logs only when the logger's cutoff is `TRACE`.
  It is skipped, at the cost of one or two integer comparisons, whenever
  its level is `OFF` or more verbose than the current cutoff. The variable is read from the environment once;
  setting the verbosity through the `vtkPVLogger` API does not reach this
  VTK header. With `GS_CATALYST_TIMERS=1`, `catalyst_timers.py` reports it
  as `block_sort`, summed over every call in the step: two per frame for
  the rank ordering, plus any multi-block volume mapper's own block sort.

The cost is the number of pairs visited. For very uneven layouts it can
reach O(P^2): up to 64 visits per pair, and O(G P) for G boxes with invalid
bounds. No fallback bounds that time; only memory is capped.

A standalone check against the stock sort is in
`/scratch/kressjm/vv-pv-blocksort/unittest/`: 391 layouts, plus one test
per review finding, each of which fails on v1 and passes on v2. The
overflow case is caught with UBSan at `-O0`.

`CATALYST_LIB_PATH` and `config.bash` name the v1 install. To move to v2:
- point both at `paraview-6.2.1-gcc13-blocksort2-build`;
- relink Gray-Scott and the reader against it (or apply the `chrpath` swap
  below);
- rebuild the staging tarball.

`test_generator_paraview_install_has_its_patch_here` checks that the
install the generator names has its patch in `patches/`.

Build the patched ParaView with `build-paraview.sh`, as for any install of
the stack ("Build provenance"). Extract the same `ParaView-v6.2.1.tar.xz`
the superbuild uses (md5 `03e506bfae393c0f0c9b7692d99aa81b`), apply the
patch, record its hashes, and pass the tree with `--paraview-source`. The
script then configures `paraview_SOURCE_SELECTION=source` with the rest of
its configuration unchanged, checks the compiler of every installed object,
and writes `build-provenance.json`. It refuses a tree without
`PATCH_PROVENANCE.txt`, and copies that file to
`install/PARAVIEW_SOURCE.txt`, which is where the patch hashes live:
`build-provenance.json` describes the superbuild checkout and lists the
patched tree only in its configure arguments. For example, for v2:

Run it as a script (`bash recipe.sh`), not pasted into a login shell:
`set -e` stops it at the first failure. Set `H` to your checkout of this
repository. The patch is applied only if a dry run applies every hunk, so
a failed patch stops the recipe before any hashes are recorded or a build
starts, and leaves no partly patched tree. `build-paraview.sh` itself
refuses a tree without `PATCH_PROVENANCE.txt`.

```bash
set -euo pipefail
S=/scratch/kressjm/Visualization_Vignettes/software
H=/path/to/your/checkout/Miniapps/gray-scott/sites/shaheen   # replace
mkdir $S/paraview-6.2.1-blocksort2-src && cd $S/paraview-6.2.1-blocksort2-src
tar -xJf $S/paraview-6.2.1-gcc13-build/downloads/ParaView-v6.2.1.tar.xz
(cd ParaView-v6.2.1 &&
    patch -p1 --dry-run < $H/patches/paraview-6.2.1-blocksort.patch &&
    patch -p1 < $H/patches/paraview-6.2.1-blocksort.patch)
sha256sum $H/patches/paraview-6.2.1-blocksort.patch \
    ParaView-v6.2.1/VTK/Rendering/Volume/vtkBlockSortHelper.h > PATCH_PROVENANCE.txt
ssh login5 "setsid nohup bash $H/build-paraview.sh $S/paraview-superbuild-6.2.1 \
    $S/paraview-6.2.1-gcc13-blocksort2-build \
    --paraview-source $PWD/ParaView-v6.2.1 > $PWD/blocksort2-build.log 2>&1 &"
```

The sweep's installs were also stripped of debug info afterwards
(`software/strip-paraview-6.2.1-gcc13*.sh`), because 11 GB of RelWithDebInfo
libraries on Lustre made Catalyst's step 0 about 30 s.

The sweep's install was built from v1 before `build-paraview.sh` existed, by
`software/build-paraview-6.2.1-gcc13-blocksort.sh`. That script has the same
options as `build-paraview.sh`, with only the source selection changed. The
install is `software/paraview-6.2.1-gcc13-blocksort-build/install`
(`BLOCKSORT_PROVENANCE.txt` there; no `build-provenance.json`, like the
other installs that predate the scripts), its staging tarball
`software/paraview-6.2.1-gcc13-blocksort-build-lib.tar`. `CATALYST_LIB_PATH`
and `config.bash` name it. Gray-Scott and the reader must load the same
VTK as the Catalyst implementation: a binary linked against the stock
install has it in its `DT_RPATH`, which wins over `LD_LIBRARY_PATH`, and
would load VTK Common from the stock install beside the patched
RemotingViews. Relink against the patched install, or (what the sweep did,
`install-meshindex-pvsort`) change the ParaView directory in the library
path of a copy with `chrpath -r`; the longer name fits once the unused
`$ORIGIN/../lib` entry is dropped. Then check with `ldd` that no library
comes from the stock install.

Finished runs keep the stock build in their settings, so a full generation
into the same `--results-dir` stops at the settings check. To redo some
runs on the patched build, move their old results aside and pass their IDs
with `--only-runs <file>`: only those runs are generated and checked.
Catalyst numbers above about 1,000 ranks taken with the stock build include
the sort; those taken with the patched build do not.

For reference only, the minimal superbuild configuration from before
`build-paraview.sh`. Do not build an install that runs use with it:
`build-paraview.sh` holds the configuration and the checks.

```bash
cmake -DCMAKE_BUILD_TYPE=RelWithDebInfo -DUSE_SYSTEM_mpi=ON -DUSE_SYSTEM_python3=OFF \
    -DENABLE_catalyst=ON -DENABLE_mpi=ON -DENABLE_netcdf=ON -DENABLE_hdf5=ON \
    -DENABLE_python3=ON -DENABLE_openmp=ON -DENABLE_ospray=ON ../paraview-superbuild
```


# Vignette builds (#182)

The gsNN vignettes run against the site ParaView module
(`paraview/6.2.1-mesa`), which keeps Viskores on (64-bit IDs, TBB and
OpenMP) so ParaView's Viskores-accelerated filters stay available to users
and to Catalyst. That rules out one gray-scott with both Catalyst and
Ascent: Ascent 0.9.6 brings its own Viskores 1.2.0 (32-bit IDs, MPI,
rendering). Both define the same `viskores::` CMake targets, so the
configure fails, and both export the same C++ symbols, so one process can't
hold both. The vignettes therefore use one binary per backend:

| Build | Links | Run environment | Harness variable |
|---|---|---|---|
| Catalyst | the site ParaView 6.2.1 of `/sw/vis2/shaheen3.2026.12.3`, its Catalyst 2.1.0 and **the ADIOS2 2.13.0 that ParaView uses** | `MODULES.sh` loads that ParaView | `GS_BIN_CATALYST` |
| Ascent | Ascent 0.9.6 (mesh-index patch) with its own Viskores; VTK from our ParaView 6.2.1 build (Viskores off); ADIOS2 52de5a205 without the arena | `MODULES.sh` loads no ParaView | `GS_BIN_ASCENT` |

Choose the binary by variant (`GS_BIN_CATALYST`, `GS_BIN_ASCENT`). Each runs
in the environment of the `MODULES.sh` beside it.

```bash
# From Miniapps/gray-scott. Catalyst build: a new prefix; the install gets
# its MODULES.sh.
bash sites/shaheen/build-gs-catalyst.sh <catalyst prefix>
# Ascent build: no Catalyst; config.bash's VTK_DIR is our ParaView build (Viskores off)
S=/scratch/kressjm/Visualization_Vignettes/software
bash sites/shaheen/build-gray-scott.sh build-gs-ascent <prefix> \
    -DENABLE_ASCENT=ON -DENABLE_CATALYST=OFF -DENABLE_ADIOS2=ON \
    -DAscent_DIR=$S/ascent-0.9.6-gcc13-meshindex-install/ascent-checkout/lib/cmake/ascent \
    -DADIOS2_DIR=$S/adios2-52de5a205-noarena-gcc13/lib64/cmake/adios2
cp sites/shaheen/MODULES-ascent.sh <prefix>/MODULES.sh
```

**The site rebuilds its ParaView under the same version.** The default
`paraview/6.2.1-mesa` was 2026.11 at first, 2026.12.3 on 28 Dec 2026 and
2026.12.4 on 29 Dec. A binary runs only with the build it was linked to: with
another one it finishes and then aborts at exit, for the reason below. So
`MODULES-catalyst.sh` names one build and loads that one, whatever the default
is, and `build-gs-catalyst.sh` links the same one. To move to a newer build,
change `_vis2` in `MODULES-catalyst.sh` and build into the prefix that the file
then names, `catalyst-pv<build>` in `/scratch/kressjm/vv-gs-builds/`.
2026.11 also has no NumPy, which a Catalyst script may want.

The current builds are `catalyst-pv2026.12.3` and `ascent-0.9.6` in
`/scratch/kressjm/vv-gs-builds/` (both 30 Dec 2026). A vignette fails when its
gray-scott was built from other source than the checkout's
([the build check](../../../../In_Situ_Vignettes/README.md#the-gray-scott-in-situ-vignettes-gsnn)),
so once that source has changed, build your own. Do not use the older
`b33ee2b9/install-catalyst-siteadios` there: it was built with 2026.11, but its
`MODULES.sh` loads the default ParaView, now a newer build.

**Why the Catalyst build uses ParaView's ADIOS2.** Catalyst's Python
modules load `vtkIOADIOS2`, and with it the site ParaView's ADIOS2. That was
2.12.1 in the 2026.11 build. A gray-scott linked against our own 2.13 then
held two ADIOS2 libraries in one process. They share the unversioned
`libadios2_core_derived.so` and `libadios2sys.so`, and their C++ symbols
clash. The run finishes and writes every image, then aborts at exit (`malloc_consolidate(): unaligned fastbin
chunk detected`, SIGABRT in `vtkPVGenericOutputWindow`'s static
destructor). On 7 Dec 2026, `LD_DEBUG=files` showed both versions loaded,
and the same source linked against 2.12.1 exited cleanly on 8 ranks. CMake
now stops such a build (`cmake/gs_single_adios2.cmake`,
`GS_ALLOW_SECOND_ADIOS2=ON` overrides it). The in transit sweep is
unaffected: its ParaView build ships no ADIOS2.

**Ibex** needs the same two builds (`sites/ibex/README.md`).


# Build provenance

Every build script for the stack sources `build-provenance.sh` and
`build-gray-scott.sh` checks the programs it installs:

| Script | Builds | Install gets |
| :--- | :--- | :--- |
| `build-ascent.sh` | Ascent 0.9.6 with the mesh-index and image-times patches, and Conduit 0.9.9, Viskores 1.2, RAJA, Umpire, MFEM, HDF5 and the rest when not reused | `build-provenance.json` in `ascent-checkout/` and in each dependency directory it built |
| `build-adios2.sh` | ADIOS2 from a checkout at the pinned commit, minimal transport options | `build-provenance.json` |
| `build-paraview.sh` | the ParaView 6.2.1 superbuild, Viskores off | `install/build-provenance.json` |
| `build-gray-scott.sh` | `gray-scott` and `analysis-reader` with `config.bash` (extra CMake arguments override it, except the install prefix: that is its second argument only, and the build stops if CMake records another) | `build-provenance.json`, `build-libraries.json` |
| `build-gs-catalyst.sh` | `gray-scott` with Catalyst for the in situ vignettes, through `build-gray-scott.sh` | the same, and `MODULES.sh` |
| `build-darshan.sh` | Darshan 3.4.7 | `build-provenance.json` |

The provenance checks assume a plain configure: `build-gray-scott.sh`'s
prefix check guards against honest mistakes, and custom cache (`-C`) or
project-include scripts that change the install location are not
supported.

A build stops before it configures if `DESTDIR` or `CMAKE_INSTALL_MODE` is
set, by the caller or by a module (`bp_check_environment`). `DESTDIR`
installs somewhere other than the prefix, so the record would describe an
older build's files; `CMAKE_INSTALL_MODE` can install links into the build
directory instead of the files. `build-gray-scott.sh` also refuses a set
`GS_SOURCE_DIR`, because its record describes the checkout it is in.

Each one, before it configures, loads the environment with `module swap`
and then **checks it rather than trusting the load** (`bp_check_compiler`):
`PE_ENV` is `GNU`, PrgEnv-gnu and no other PrgEnv is in the module list,
both wrappers' `--version` is GCC 13, and a small OpenMP program compiled
with `CC -fopenmp` is read back as built by GCC 13 and needing `libgomp`.
Any failure stops the build. After installing, `bp_check_install` reads
every ELF file in the install (its `.comment` names the compiler; its
`DT_NEEDED` the runtimes) and stops on an object built by CCE or another
GCC major, or needing `libcraymp` or `libmpi_cray`. Prebuilt binaries a
build downloads are listed instead (the superbuild's ISPC and uv, built
with GCC 7 and 10). `build-provenance.json` then records the component,
the compiler (`cc`/`CC --version`, `PE_ENV`, craype and cray-mpich
versions), the loaded modules, the source commit and `describe` with any
local diff (the patch; for a `git archive` export, as gray-scott is built,
the commit that `git archive` wrote into `cmake/git_archive_commit.txt` and
`describe` "archive", which is how the gs vignettes tie a run's
`gs_build.json` to the record; git is asked only when the commit it checks
out holds the source's files (for gray-scott, its own
`cmake/gs_build_info.cmake`), so a copy inside another checkout does not
take that checkout's commit; for a gray-scott source copied another way, or
one git gives no commit for, `GS_SOURCE_COMMIT`, `describe`
"GS_SOURCE_COMMIT", which the gs verdicts do not take for a checkout git
refuses or has staged without a commit), the configure
arguments, the compiler flags and those of CMake's own variables that shape
a build, as set in the environment (`environment`; of any other `CMAKE_`
variable only that it was set), for gray-scott also the flags and
package paths CMake ended up with (`cmake_cache`), the SHA-256 of
each program installed at the top of the install directory (`programs`,
which a run's `gs_build.json` is matched by; for gray-scott only the
programs in this install's `install_manifest.txt`, not an older one left
there), the script and its
checksum, the log, the host, the user, the date and the install check's
result. Every job copies the record into its libraries report, so a value
that looks like a token, a password or a key, or whose name does, or that is
a URL with a user in it, is recorded as `<...>`. A pattern can miss one: keep
secrets out of a build's flags. `build-gray-scott.sh` holds its install
prefix and its build directory (`.build-lock` in each) from before it
configures until the record is written, and stops if another build holds
one. It removes an older build's records from the prefix before it installs. A
build that you stop with `kill` frees both directories when its step has
ended; after `kill -9`, check that no `cmake` or `make` of it still runs,
then remove the `.build-lock` that the next build's message names. (Its
`python3` needs no check: only the script itself puts a record in the prefix.)
The script
also runs the library check below on the
installed programs and stops if they mix builds, so the CCE-built Ascent
would have been refused when the sweep's `install-meshindex` was linked.

**Every run records the libraries it loads.** Each generated job runs
`2026-WOIV-scripts/library_provenance.py` on its two programs before the run,
with the job's own library path, and writes `<id>_libraries.json` beside the
results: every library, the compiler that built it, the
`build-provenance.json` it came from (the nearest one in its directory or a
parent), and per program the OpenMP runtimes and MPI libraries loaded. If a
process loads more than one OpenMP runtime or MPI library, or libraries of
ours (outside `/usr`, `/lib` and `/opt`) built by more than one compiler or
not by GCC 13, it prints `WARNING: BUILD PROVENANCE` lines in a banner of
`!` to the job's output. The job goes on: the check never stops a run, and
it uses the node's system `python3` (3.6), never the venv, and takes 1 to 6 s
before the run starts (29 Nov 2026, a compute node, both A/B builds). The generator
makes the same check once on `--bin-path` and refuses to write the jobs if
it fails; `--allow-mixed-builds` overrides that for a deliberate A/B.
`corpus_index.py` adds `build_warnings` and `openmp_runtimes` columns from
`<id>_libraries.json`. A run from before can be checked from its ldd
capture: `library_provenance.py --ldd-file runs/<id>_tel_ldd.txt` (the
OpenMP and MPI checks need only the names; compilers are read from the
files as they are now). Libraries preloaded with `LD_PRELOAD` (Darshan,
still the GCC 12 build) and modules loaded with `dlopen` (OSPRay's) are not
in ldd's list and not checked.

**Why (23-29 Nov 2026).** The mesh-index Ascent the sweep used from
23 Nov (`vv-ascent-index/build.sh`) ran `module load PrgEnv-gnu/8.6.0`,
which failed against the login node's PrgEnv-cray. CMake found
`CrayClang 19.0.0` and `OpenMP_CXX_LIB_NAMES=craymp`, and every Ascent
library needed `libcraymp.so.2` and `libmpi_cray.so.12` while the rest of
the stack was GCC 13 with `libgomp` and `libmpi_gnu_123`. Every Ascent rank
of the sweep held both pairs. Inline Ascent volume runs spun for hours at
the first execute; the others ran, slower. Nothing flagged it: the run
metadata records Gray-Scott's own compiler (GNU 13.3.1), the job's module
list was PrgEnv-gnu, and the libraries list and the telemetry's ldd capture
showed `libmpi_cray` and `libcraymp` in every run without anything reading
them. All 248 Ascent runs in the results from 23 to 28 Nov are affected
(`library_provenance.py` on their `_tel_ldd.txt`). The 261 Catalyst and
ADIOS2 runs of the same days load the same libraries but never call Ascent,
so no CCE OpenMP region runs in them; their timings are not expected to
change (not measured).

A/B on 29 Nov 2026, the same sweep job scripts and binaries, only the Ascent
libraries swapped (each binary's `$ORIGIN/../lib`), two runs per build
interleaved, steps after the first (two per run):

| Configuration | Ascent time per step, CCE build | GNU build | CCE / GNU | Images |
| :--- | :--- | :--- | :--- | :--- |
| inline slices render, weak N0064 (64 nodes, 4096 ranks x 3 threads; Ascent `execute`, mean over ranks) | 0.81, 0.60 s | 0.54, 0.42 s | 1.5 | identical (6 of 6 per step) |
| in transit slices render, 64 + 4 nodes (32 reader ranks x 48 threads; reader `Vis_Time`) | 4.20, 4.25 s | 0.66, 0.68 s | 6.3 | identical except 1 to 3 pixels at one spot, which also differ between runs of one build |

The sweep's own CCE runs of the same configurations agree (inline 0.71 to
1.10 s, in transit 4.19 to 4.28 s). First steps: inline 3.0 and 3.9 s
(CCE) against 3.4 and 4.2 s (GNU), in transit 6.7 and 7.4 s against 3.0
and 2.9 s. Every CCE rank printed Cray's OpenMP "oversubscription" warning;
no GNU rank did.

# Performance scripts

## Creating python environment
```bash
cd /scratch/kressjm
module load python
python3 -m venv perf_env
source perf_env/bin/activate
pip install --upgrade pip
pip install pandas numpy matplotlib
```

## Generate the stats
```bash
# reduce_timers.py reads either format: the per-rank writer_timers/*.csv files
# of runs made before #26 (the 2026 WOIV runs), or a newer run's perf/<run>
# directory (steps/node_*.jsonl, or steps/rank_*.jsonl before schema 4).
# The summary CSV is the same, so
# plot_performance.py works on both. scripts/perf_report.py (README.md,
# Performance) also reads new runs.
python3 reduce_timers.py paper1_func_N0064_baseline/writer_timers summary_baseline.csv
python3 reduce_timers.py paper1_func_N0064_inline_adios_data/writer_timers summary_adios_data.csv
python3 reduce_timers.py paper1_func_N0064_inline_ascent_data/writer_timers summary_ascent_data.csv
python3 reduce_timers.py paper1_func_N0064_inline_ascent_render/writer_timers summary_ascent_render.csv
python3 reduce_timers.py paper1_func_N0064_inline_catalyst_data/writer_timers summary_catalyst_data.csv
python3 reduce_timers.py paper1_func_N0064_inline_catalyst_render/writer_timers summary_catalyst_render.csv
python3 reduce_timers.py paper1_func_N0064_transit_catalyst_render/writer_timers summary_catalyst_intransit_render.csv
python3 reduce_timers.py paper1_func_N0064_transit_ascent_render/writer_timers summary_ascent_intransit_render.csv
# Kombyne: only the 2026 WOIV runs have these (made on Ibex; see Kombyne above).
python3 reduce_timers.py paper1_func_N0064_inline_kombyne_data/writer_timers summary_kombyne_data.csv
python3 reduce_timers.py paper1_func_N0064_inline_kombyne_render/writer_timers summary_kombyne_render.csv
python3 plot_performance.py
# A run from a current build: pass its perf/<run> directory instead
# (replace <run> with the run directory name, e.g. 20261109-105657_none_np2).
python3 reduce_timers.py paper1_func_N0064_baseline/perf/<run> summary_baseline.csv
```

# Paper 2: runs at scale

## Generate and submit
`generate_experiments.py` writes one sbatch script per run into
`generated_scripts/` and a run directory per run under `--results-dir`.
`orchestrate.py` selects and submits them. It takes only the runs that the
last generation listed in `generated_scripts/run_sizes.tsv`, and only scripts
that write to the `--results-dir` it is given. A script left by an earlier
generation (more repeats, another `--transit-gaps`, another results directory)
is named (`[NOT LISTED]`, `[OTHER RESULTS]`) and left out. The list is written
new each time, with `--only-runs` and `--sizes-only` too, so give the options
that add runs (`--repeats`, `--counters`, `--transit-gaps`) every time.
`generate_experiments.py`
writes the paths it is given into those scripts unquoted, so it accepts
only letters, digits and `. _ - + /` in them (no spaces or other shell
characters) and stops otherwise; `orchestrate.py` does not check them.

```bash
cd /scratch/kressjm/Visualization_Vignettes/Miniapps/gray-scott/runs
python3 ../sites/shaheen/2026-WOIV-scripts/generate_experiments.py \
    --repo-path /scratch/kressjm/Visualization_Vignettes/ \
    --bin-path /scratch/kressjm/Visualization_Vignettes/Miniapps/gray-scott/install/ \
    --results-dir /scratch/kressjm/Visualization_Vignettes/Miniapps/gray-scott/runs/

# Submit by simulation node count, grid size (L) or workload; --dry-run lists them.
python3 ../sites/shaheen/2026-WOIV-scripts/orchestrate.py \
    --results-dir /scratch/kressjm/Visualization_Vignettes/Miniapps/gray-scott/runs/ \
    --paper paper2 --nodes 64 --submit
python3 ../sites/shaheen/2026-WOIV-scripts/orchestrate.py \
    --results-dir /scratch/kressjm/Visualization_Vignettes/Miniapps/gray-scott/runs/ \
    --paper paper2 --grid 1024 --dry-run
```

Do not run the orchestrator from the Python environment made for the
analysis scripts: inside a run that environment breaks Catalyst. Each job
activates it (`--perf-env`, default `/scratch/$USER/perf_env`) only after
the run, to reduce its timings.

Before submitting, run the same jobs at small scale on the workstation with
`sites/kw61316/run_generator_locally.py` (see that site's README).

The generator leaves an initialisation run directory that already holds
`data/checkpoint.bp` alone (its settings belong to that checkpoint), so
results directories can link to existing checkpoints.

`--grid` exists to submit one grid size at a time, for example to stage only
that size's restart files on fast storage.

Paper 2 workloads: baseline, ADIOS2 data, and for Ascent and Catalyst data,
slices (`render`), `volume` and `isosurface`; inline for strong and weak
scaling, in transit for three sizes and a staging-node sweep at 4096 nodes.
In transit ADIOS2 data uses the reader's `adios_writer` backend, so the
staging nodes write the data. Paper 1's jobs are unchanged (501 steps).

The volume workloads are comparable between the backends: both render `v`
over the full grid with the same colours, opacity ramp and range (0 to 1).

Knobs to turn during scale testing:
* **Fan-in:** the staging node counts in `TRANSIT_CONFIGS` and
  `TRANSIT_SWEEP_CONFIGS` (see Fan-in below).
* **Ascent volume samples:** `--volume-samples-per-cell` (default 9). Ascent
  takes `samples` per ray across the whole grid; about 9 per cell crossed
  keeps the image free of banding that changes with the rank count, which
  is 63,851 samples at 4096^3. Fewer is cheaper.

## Repeats and large runs

Every measured run is generated three times (`--repeats`, default 3), as
`<id>_r01`, `<id>_r02` and `<id>_r03`, each with its own results directory
and job; Paper 1's runs and the initialisations stay single (the repeats
share the checkpoint). Each run's settings record `repeat_of`, `repeat`
and `repeats`. One run is easily skewed by a noisy node or a busy file
system (the Catalyst start-up swings between 6 and 25 s on the same
build, Catalyst reader performance below), so a configuration is judged by
the median of its repeats, as the regression suite does with `--repeat`.

`orchestrate.py --submit` shuffles the submission order (the seed is
printed; `--seed` reproduces an order, `--no-shuffle` keeps name order), so
one configuration's repeats are spread over time rather than run back to
back. It appends one line per submission (time, seed, run, nodes, Slurm job)
to `<results-dir>/submissions.tsv`.

`corpus_index.py` writes `<prefix>_repeats.csv` next to the index: per
configuration (one row for each way it was launched, `fixed_addresses` and
`catalyst_staged`, and for each length, `steps` and `plotgap`), the number of runs and, for the reader and writer step,
`Vis_Time`, `ADIOS_Wait` and io times, the median, minimum, maximum, spread
and the outlier runs (further from the median than 3 scaled median absolute
deviations, at least 10% of the median and at least 50 ms). With only two
usable runs (a repeat failed) a spread over 25% is flagged instead. It prints the configurations
with an outlier. Rerun an outlier as a fourth repeat rather than dropping
it, and keep it in the corpus with its flag.

Large runs (since 21 Nov 2026):
* `workq` caps a job at 2048 nodes; the generator adds `#SBATCH --qos=ex`
  to larger jobs and gives them at least an hour (start-up grows with the
  node count).
* James's standing OK covers jobs up to about 3500 nodes, and a few over
  (the 3536-node 3328 + 208 layout: its ADIOS2 transport run was clean on
  21 Nov 2026, job 16126972, 6 min 38 s; validate one Ascent and one Catalyst
  run at that size before queueing its repeats). `orchestrate.py` holds anything
  above 3500 nodes except the sizes in `APPROVED_SIZES` (3536) (the 4096-node strong, weak, hero and staging-sweep
  runs) unless `--allow-over-limit <name part>` names it, which needs his
  approval for those runs. If that holds every selected run, it submits
  nothing rather than the initialisations alone (`--mode init` and
  `--paper init` still submit them).
* The in transit ladders (`SCALE_CONFIGS`, `PIPE_CONFIGS`,
  `ADIOS_SWEEP_CONFIGS`) run to 2048 + 128, 3072 + 192 and 3328 + 208 nodes
  (13 dragonfly groups), 4096^3 inline strong scaling adds 2048, 3072 and 3328 nodes, and `hero3072` (3072 +
  192 at 8192^3) is the strong-scaling point below the 4096-node hero run.
  3072 is exactly 12 of Shaheen III's 256-node dragonfly groups. A node
  count that is not a power of two splits L unevenly by at most one cell
  per rank (at 3072 nodes, 85 or 86 cells in z at 4096^3).

### Outputs per run and steps between them

A Paper 2 run has 3 outputs, 20 steps apart (41 steps), unless the generator
is told otherwise:

* `--outputs N`: N outputs for every Paper 2 run that writes no full data.
  Baselines get the same number of steps.
* `--data-outputs N`: the same for the runs that write full data. They have a
  setting of their own because each output stays on disk until the run is
  reduced: at 3072 nodes one Catalyst or Ascent output is about 197,000
  files. Overwriting the last output instead would change what is measured
  (see Reader overwrite below).
* `--transit-gaps STEPS ...`: also generates the in transit rendering runs
  with that many steps between outputs, as
  `paper2_transit_<name>_g<STEPS>_N...`. A gap must divide 1000, so that the
  first output is at the restart step.

The first output of a run costs more than the later ones, so 3 outputs leave
two to measure a later one with. In 64-node runs with 26 outputs (2048^3,
Nov 2026), the median of 2 consecutive later outputs was up to 14% from the
median of all 25 for inline rendering and up to 86% for inline full data;
with 10 it was up to 2% and 20%.

The gap decides whether an in transit simulation waits for its reader. At 512
nodes (4096^3, runs of 6 Dec 2026) 20 steps take about 1.1 s and the reader
needs 3.1 s (Catalyst) to 3.7 s (Ascent) for a slice, so the simulation always
waits; from about 55 to 70 steps on it should not.

Runs of another length are refused in a results directory that already holds
the same run or a repeat of it.

The simulation runs with `--logging-level=WARNING`. At `INFO` every rank writes
a line to stderr at every step, and long runs on 512 nodes or more can stall,
because `srun` cannot collect the lines as fast as the ranks write them.

## Disk sizing (#198)

The generator computes every run's disk need, before any file is written,
from the settings the run will run with, and records it three ways:

* `<output-dir>/run_sizes.tsv`, one line per run (refused runs too):
  `id`, `nodes` (simulation plus staging), `bytes`, `files` (the most the
  run holds at once), then `data_bytes`, `data_files` (the backend output
  alone; for an initialisation, its checkpoint), `output_steps`,
  `held_bytes`, `held_files` (the checkpoints held beside it), `fits`
  (`yes` or `no`) and `sized_from` (below). Columns may be added; read them
  by name.
* `expected_output` in each run's `settings.json`: the same numbers plus
  the quota used. The programs ignore the key.
* A line per configuration that cannot fit the quota less the checkpoints
  held (`WARNING: cannot fit <id> (x3): needs ...`). With `--quota-tib` or
  `--quota-files` (either turns refusal on; the other keeps its default of
  31 TiB or 2,000,000 files, Shaheen's `lfs quota -u` limits on 29 Nov
  2026) such runs are left out instead (`Refusing <id> ...`): no script is
  written and no run directory is made. Every script already in the output
  directory whose run cannot fit is removed, because `orchestrate.py`
  submits every run that is listed, refused ones included; that includes other
  repeat layouts (`<id>.sbat`, `<id>_rNN.sbat`), which it would leave out but
  which could be submitted by hand, each judged by its own size: a run this generation
  writes by this generation's settings, any other by the settings recorded
  in its run directory (`Kept ...: its own run fits` when a refused
  configuration's older script fits), and one with no recorded settings by
  this generation's sizing of its configuration, which the line says. A run directory an
  earlier generation made is not removed, and nothing in it is: refusing a
  run frees no space. Refused runs stay in `run_sizes.tsv` with `fits` `no`.

Which settings a run is sized from (`sized_from`):

* `generated settings`: the runs this generation writes, with this
  generation's flags.
* `recorded settings`: every run it does not write (all of them with
  `--sizes-only`, the others with `--only-runs`) is sized from the
  `settings.json` (and `settings-stage.json`) in its run directory, so a
  sweep whose runs were generated with different flags or builds (for
  example three-step reader output for most runs and
  `--transit-data-overwrite` for a few regenerated ones) is sized run by
  run, not by one set of flags. A run whose directory has no usable
  settings (never generated, or moved aside for a rerun) falls back to this
  generation's flags: pass the flags it will run with.
* `checkpoint on disk`: an initialisation that already holds its
  checkpoint is never rewritten, so its bytes and files are counted on
  disk, and the checkpoints held beside every run are the real ones.

`--sizes-only` writes `run_sizes.tsv` and nothing else, for a sweep that is
already generated (pass `--repeats`, `--counters` and `--transit-gaps` as it
was generated: `orchestrate.py` leaves out a run that is not listed).

How a run is sized (`run_output_estimate`):

* **Output steps**: every step from the restart step (the parent
  checkpoint's) to `steps` that is a multiple of `plotgap`, as
  `simulation/main.cpp` loops; 3 for the Paper 2 runs unless `--outputs` or `--data-outputs` says
  otherwise, none for a baseline
  (its `plotgap` is past its last step). With `overwrite_last_step` (Paper 1
  inline data, or the reader with `--transit-data-overwrite`) one step is
  kept.
* **ADIOS2 (BP5)**: u and v, doubles, each point once: 16 L^3 bytes per
  step, plus 2 kB of metadata per writer rank per step; `NumAggregators`
  subfiles plus 4 (`md.0`, `md.idx`, `mmd.0`, `profiling.json`), however
  many steps. Inline the simulation writes (one aggregator per simulation
  node); in transit the reader does (`adios_writer`, one per staging node).
* **Catalyst data**: one `.vti` per rank per step plus a `.vtpd`, with u and
  v on points and `vtkGhostType` (1 byte) on cells over each rank's ghosted
  block. Split over p ranks along an axis, the simulation's blocks hold
  L + 2p points (one halo layer each side) and the reader's pieces
  L + p - 1 (one shared plane), so the ghosts cost 0.3 to 5%.
* **Ascent data**: the same files and blocks, u and v plus the int32
  `ascent_ghosts`, times 0.66: Conduit's HDF5 relay compresses large
  arrays, measured 0.652 to 0.658 of raw on the sweep's fields. This ratio
  depends on the data; a much noisier state would compress less.
* **PVTI** (Paper 1 baselines with output): sized as Catalyst plus a
  1-byte ghost array on points, uncompressed. Since #181 PVTI writes u and
  v on each rank's owned cells only (one shared point plane, no ghost
  arrays), so this errs high. Kombyne data is sized the same way. Neither
  is measured: the baselines write nothing, and Shaheen has no Kombyne.
* **Renders**: one image per output step (three for Paper 1's Kombyne render:
  x, y and z slices), 8 MB allowed (2 to 5 MB written).
* **Every run**: 2 MB and 2 files per node, plus 512 MB and 200 files, for
  logs, the per-node timings and telemetry before the reduction tars them
  (6.8 GB and about 8,230 files at their largest for a 4096-node run of 41
  steps). Every further step adds 550 bytes per simulation rank (508 to 510
  measured): a 4096-node run of 2501 steps needs about 355 GB until its
  reduction. Above 256 MB of step log per node, about 7,600 steps, the
  program writes one file per rank instead of one per node, and they are
  counted.
* **Checkpoints held**: every initialisation the runs restart from (9.14
  TiB for 1024^3 to 8192^3), counted on disk where it exists, otherwise
  sized as a one-step BP5 write. The existing checkpoints were written with
  one subfile per node by an older `adios2.xml` (about 3,150 more files
  than a new one), which is why they are counted rather than estimated.

Against what the sweep wrote (`runs/<id>_data_output.json`, the files and
bytes each reduction deleted; checkpoints under `runs/init_*/data`;
22 to 29 Nov 2026; every repeat of a configuration wrote the same within
1 MB):

| Run | Written | Estimated | Bytes | Files |
| :--- | ---: | ---: | ---: | ---: |
| `paper2_strong_N0256_adios_data` (inline, 4096^3) | 3.2986 TB, 260 files | 3.2986 TB, 260 | +0.00% | same |
| `paper2_strong_N4096_adios_data_r01` | 3.2993 TB, 4,100 | 3.3001 TB, 4,100 | +0.03% | same |
| `paper2_transit_small_N0064_adios_data` (64 + 4, 2048^3) | 0.4123 TB, 8 | 0.4123 TB, 8 | +0.00% | same |
| `paper2_transit_compressed_N0512_adios_data` (512 + 32) | 3.2985 TB, 36 | 3.2985 TB, 36 | +0.00% | same |
| `paper2_strong_N0256_catalyst_data` | 3.6393 TB, 49,155 | 3.6393 TB, 49,155 | +0.00% | same |
| `paper2_strong_N4096_catalyst_data_r01` | 3.8345 TB, 786,435 | 3.8351 TB, 786,435 | +0.02% | same |
| `paper2_transit_compressed_N0512_catalyst_data` | 3.5193 TB, 771 | 3.5183 TB, 771 | -0.03% | same |
| `paper1_func_N0064_inline_catalyst_data` (overwrite) | 0.1528 TB, 4,097 | 0.1528 TB, 4,097 | +0.00% | same |
| `paper2_weak_N0008_ascent_data` (1024^3) | 0.0440 TB, 1,539 | 0.0443 TB, 1,539 | +0.81% | same |
| `paper2_strong_N0256_ascent_data` | 2.7924 TB, 49,155 | 2.8182 TB, 49,155 | +0.92% | same |
| `paper2_strong_N2048_ascent_data` | 2.9090 TB, 393,219 | 2.9180 TB, 393,219 | +0.31% | same |
| `paper2_transit_compressed_N0512_ascent_data` | 2.6961 TB, 771 | 2.7299 TB, 771 | +1.26% | same |
| `paper1_func_N0064_inline_ascent_data` (overwrite) | 0.1178 TB, 4,097 | 0.1182 TB, 4,097 | +0.35% | same |
| baselines | 0 | 0 | | |
| `init_N2048_L8192` checkpoint | 8.7963 TB, 2,052 | 8.7964 TB, 5 | +0.00% | older layout |
| `init_N1024_L4096` checkpoint | 1.0996 TB, 1,028 | 1.0996 TB, 5 | +0.00% | older layout |
| `paper2_transit_hero3072_N3072_adios_data` | 21.85 TB, 195, stopped at the quota | 26.39 TB (24.0 TiB), 196 | | |

Runs that died part way (the inline Ascent data runs at 3072 and 3328
nodes, section 1 of the 29 Nov investigation) wrote less and are left out.

At the 31 TiB quota with the 9.14 TiB of checkpoints held, 21.86 TiB is
left, and the generator reports 12 configurations (36 runs) that cannot
fit: every 8192^3 ADIOS2 data run (24.0 TiB: inline weak N4096, hero,
hero3072 and the three staging-sweep sizes) and every 8192^3 Catalyst data
run (25.6 to 26.7 TiB). `--transit-data-overwrite` brings the in transit
Catalyst ones to one step (8.5 TiB). The 8192^3 Ascent data runs need
19.9 to 20.7 TiB: they fit, but only on an otherwise empty quota.

### Feeding a sweep with the sizes

`large-runs/feed_sizes.sh`, sourced by a feeder, defines `need_of` (TiB,
rounded up), `files_of` and `size_refused` from the `run_sizes.tsv` beside
each script, so `generated_scripts/` and `generated_scripts_flash/` each
use their own. A run with no row is unknown, not small: it counts as the
whole quota (`FEED_UNKNOWN_TIB`, `FEED_UNKNOWN_FILES`), so it is never
submitted, and a line on stderr names it. To use it in the sweep's
`feed.sh`:

1. Write the manifests without touching the sweep:
   `generate_experiments.py --sizes-only` with the sweep's `--repeats` and
   `--results-dir`, and `--output-dir` set to each scripts directory. Each
   run is sized from its own recorded settings.
2. Delete the feeder's `need_of() {...}` and `files_of() {...}` lines
   (they are redefined on every pass, so they would override the sourced
   ones) and source the file once, near the top:
   `. <repo>/Miniapps/gray-scott/sites/shaheen/large-runs/feed_sizes.sh`.
3. Reserve for every queued sweep job, not only ADIOS2 data runs: change
   `grep -E 'generated_scripts(_flash)?/.*adios_data'` in the reservation
   loop to `grep -E 'generated_scripts(_flash)?/'` (renders need well
   under 1 TiB, which `need_of` rounds up to 1).
4. Refuse instead of waiting forever, first thing in the candidate loop:

   ```bash
   if size_refused "$cand"; then
     echo "$(date +%FT%T) refusing $(basename "$cand" .sbat): needs $(need_of "$cand") TiB and $(files_of "$cand") files, more than the quota less the checkpoints (run_sizes.tsv)"
     echo "$cand" >> feed-done.txt; continue
   fi
   ```

The feeder's own free-space arithmetic is unchanged: it reads the real
usage from `lfs quota`, which already includes the checkpoints.

## Transport matrix (#72 step 1)
`--paper xport` selects 16 short in transit jobs (101 steps, 6 outputs):

* SST data plane: RDMA or MPI;
* reader: Ascent or Catalyst slices;
* launch: one MPMD `srun` (`mpmd`), or two `srun` steps, one per program,
  sharing the job's VNI (`steps`: `#SBATCH --network=job_vni` and
  `srun --network=job_vni`, so SST can connect across steps);
* fan-in in tasks: 16:1 (8 + 4 nodes, 1024^3) or 128:1 (64 + 4 nodes, 2048^3).

```bash
python3 ../sites/shaheen/2026-WOIV-scripts/orchestrate.py \
    --results-dir /scratch/kressjm/Visualization_Vignettes/Miniapps/gray-scott/runs/ \
    --paper xport --submit
```

## Scaling runs (#72 step 2)
`--paper scale` selects 12 jobs: RDMA, Ascent and Catalyst slices, MPMD and
two-step launch, at 256 + 16, 512 + 32 and 1024 + 64 nodes (4096^3 from the
existing checkpoint, 128:1 fan-in in tasks, 101 steps, 45 minute limit).

Node limits: the `workq` QOS caps each user at 2048 nodes across all running
jobs (`sacctmgr show qos workq`), so 1024 simulation nodes plus readers is
the largest power-of-two simulation that fits. The `ex` partition allows up
to 4608 nodes but needs permission to use; these jobs stay on `workq`.

Each job prints `PHASE` lines (seconds since the epoch): `job_start`,
`run_start`, `run_end` and `post_end`. With the performance log's
`restart_read_s` and the `writer_open` timer (the SST rendezvous wait) they
give setup, startup, steps and shutdown separately.

In `steps` jobs each step's exit status is printed (`Simulation exit status:
N, reader exit status: M`), and the job's status is the first non-zero one. If the first step to end
failed, the other is stopped (as `--kill-on-bad-exit` does for MPMD).

## In transit reader costs
`--paper pipe` selects the `pipe_*` jobs: Ascent and Catalyst slices,
volume and isosurface, RDMA, one MPMD `srun`, 101 steps (6 outputs), at
64 + 4 nodes (`f128`, 2048^3) and at 256 + 16, 512 + 32 and 1024 + 64 nodes
(4096^3), all 128:1 in tasks, except the isosurface at 256 + 16 nodes,
which runs out of memory (below). `--ascent-timings` turns on Ascent's
per-filter timings (`ascent_filter_times_<rank>.csv` in the run directory,
one file per rank, so leave it off for production runs).

Measured on the Ascent reader, 15 Nov 2026, ADIOS2 2.13.0-rc1, slab
decomposition. Times are the reader's `total_step` in seconds, averaged over
ranks and over output steps 1 to 5 (step 0 is first-touch warm-up).
"Before" is #103 with the new timers only; "after" is this change. At 64 + 4
and 256 + 16 nodes the arms ran at the same time, two runs each; at
512 + 32 the volume pair and at 1024 + 64 every pair ran one job at a
time, back to back (all six 1088-node jobs within 23 minutes), because the
`workq` limit of 2048 nodes per user, shared with other runs, did not fit
them together. Read those as single runs, with the usual cross-batch spread
of up to 2 s per step. Two arms run back to back inside one allocation do
not work: the second `srun` waits for ever ("Requested nodes are busy")
after the first one's teardown.

| Nodes | Field per reader | Slices | Volume | Isosurface |
|---|---|---|---|---|
| 64 + 4 | 2.2 GB | 5.34 -> 2.97 | 4.26 -> 3.07 | 9.75 -> 6.51 |
| 256 + 16 | 4.4 GB | 12.4 -> 6.75 | 8.43 -> 5.46 | out of memory, both |
| 512 + 32 (after with SMT) | 2.2 GB | 8.52 -> 3.96 | 3.96 -> 2.81 | 12.4 -> 9.19 |
| 1024 + 64 | 1.1 GB | 6.29 -> 3.25 | 1.96 -> 1.73 | 6.42 -> 4.66 |

Every image matches the "before" run within the spread two "before" runs
show between themselves: at most a few pixels per 2048^2 frame, on the
bounding box lines and axis labels.

**Where the time went.** Two things, both the reader's own memory
handling, neither the transport:

* *Fresh field buffers every step.* The reader declared its two field
  buffers inside the step loop, so every step allocated, zero-filled and
  page-faulted them, and freed them at the end. That was the time left in
  `Blueprint_Time` after `ADIOS_EndStep`: the new `Read_Alloc` timer
  measures 1.0 to 1.15 s per step at 64 + 4 nodes (2.2 GB per field per
  reader), 2.3 s at 256 + 16 and 0.23 s at 1024 + 64; `Read_Setup` (the
  selection bookkeeping) and `Mesh_Build` (the Blueprint mesh) are under
  1 ms. The buffers now live as long as the reader (Ascent and
  `adios_writer` here, Catalyst in #111). Alone, that
  takes 64 + 4 node slices from 5.0 to 3.7 s, volume from 4.2 to 3.2 and
  the isosurface from 9.6 to 8.7.
* *The allocator.* With the job-wide 32 MiB `MALLOC_MMAP_THRESHOLD_` (see
  "glibc mmap threshold" below), every VTK-m block larger than that is
  mapped when allocated and unmapped when freed, so each step faulted the
  same memory in again. The isosurface took 7.8 million minor faults
  (about 30 GB) and 41 s of system CPU per reader rank per step at 64 + 4
  nodes; the slices about 2 GB. The reader now runs with
  `MALLOC_MMAP_MAX_=0 MALLOC_TRIM_THRESHOLD_=137438953472`
  (`READER_MALLOC_ENV` in the generator), so freed blocks stay in the heap
  for the next step: isosurface system CPU falls to 1.9 s, slices
  3.8 -> 3.0 s and isosurface 8.7 -> 6.5 s per step. The simulation does
  not get it. The price is memory: the 64 + 4 node isosurface's peak RSS
  per reader rank rose from 26.5 to 31.7 GB (8 per node, 370 GB per node).
  It helps Catalyst's readers too (64 + 4 nodes: slices 4.8 -> 3.8 s,
  isosurface 23.9 -> 20.3 s, identical images; peak reader RSS of the
  isosurface 27.7 -> 30.5 GB), so every backend gets it, except in Paper 1's
  jobs, which keep the setup they ran with (#71).

The per-step page faults are recorded as counters (`minflt_*`, analysis
README) next to the timers.

**Ascent's own time** (`--ascent-timings`, 64 + 4 nodes, after):

* Slices: about 0.1 s per slice filter, but the slice normal to z, the
  slab axis, lies in one reader's slab, and that rank spends 0.3 s on it
  (0.8 s at 256 + 16 and 1024 + 64) while the others wait; then
  rendering and compositing, 0.25 s. A brick decomposition would share the
  z slice among readers; it was not measured here.
* Volume: rendering and compositing, 0.9 s.
* Isosurface: contour 1.7 s, then rendering the triangles and compositing,
  2.4 s. At this point of the run the v = 0.1 surface fills the whole cube
  with fine structure, so the triangle count is large.
* Ghost cells: the reader publishes an all-zero `ascent_ghosts` field
  (every cell is owned). Ascent still runs a ghost strip over it: 0.09 s
  per step on the whole mesh plus a pass after each pipeline. Leaving the
  field out (measured, not done) saves 0.05 to 0.25 s per step with the
  allocator setting, more without it.

**Threads.** The reader's 24 OpenMP threads per rank, bound `close` to
cores, are as fast as `spread` and 0.1 s faster than unbound. Both hardware
threads of the same 24 cores (48 threads, `--reader-smt`) save another
0.5 s on the 64 + 4 node isosurface, 0.1 s on volume and 0.05 s on slices.
Catalyst gains the same (64 + 4 nodes, two runs each, frames
bit-identical): isosurface 18.78 -> 18.25 s, slices 3.49 -> 3.44 s, volume
2.65 -> 2.62 s; its reader keeps `OMP_PROC_BIND=false` and gets
`LP_NUM_THREADS=48`. A node has 192 cores with two hardware threads each,
and without this the second thread of every reader core sat idle; the
reader now uses it. So it is on by default (`--no-reader-smt` turns it
off). It drops the job-wide `--hint=nomultithread` in in transit jobs.
The simulation's `srun` keeps its own, but that does not give it one
thread per core: see "Inline and in transit simulation layout" below.
Paper 1 jobs keep the setup they ran with.

**Inline and in transit simulation layout** (29 Nov 2026). Until then the
inline jobs alone carried a job-wide `#SBATCH --cpus-per-task=3` and
`#SBATCH --hint=nomultithread`. With them Slurm allocates one hardware
thread per core (192 CPUs per node instead of 384), and the simulation's
`srun` line, identical in both modes, binds each of the 64 ranks per node
to 3 whole cores (`0-2`). Without them, as in every in transit job, the
same line binds each rank to 3 hardware threads on 1.5 cores (`0-1,192`).
The packed layout is the fast one at scale. A/B at 1024 nodes, the inline
baseline as generated (A) against the same script without the two header
lines (B), A and B running at the same time, twice; per simulation step,
median over 238 steps, mean over ranks (slowest rank in brackets), seconds:

| | step | stencil | halo | kernel (sys) CPU per rank |
|---|---|---|---|---|
| A, job-wide flags (inline) | 0.088, 0.088 | 0.017 (0.045) | 0.020 (0.063) | 0.050, 0.048 |
| B, no job-wide flags (in transit) | 0.032, 0.050 | 0.022 (0.029, 0.047) | 0.003 (0.004) | 0.003, 0.012 |

B equals the simulation side of the in transit jobs at 1024 nodes, both
modes: 0.032 s, or 0.048-0.050 s when one rank is slow in every step, as in
a third of the in transit runs and the second B run here. In A each
rank's stencil is faster on its own cores, but the ranks spend a third of
their time in the kernel and every step has a rank whose stencil takes 2.6
times the median, which the halo exchange and the step barrier pass on to
all; the gap grows with node count (weak scaling:
none at 8 and 64 nodes, 2-3 times at 512). The generator now sets no
job-wide CPU layout in any Paper 2 job, so both modes run layout B (test:
`test_paper2_jobs_set_no_job_wide_cpu_layout`), and since 30 Nov layout S6
(below). Inline runs made before this used layout A.

**Simulation rank placement** (30 Nov 2026). The simulation runs one
thread per rank (the solver has no OpenMP), and `OMP_PROC_BIND=spread`
pins that thread at start-up to the first CPU of its mask. So the mask
does not give a rank more cores; it decides which one core the rank runs
on. Either way each socket's 32 ranks occupy 32 cores, one each; what the
mask changes is the span they are spread over. With 3 CPUs per rank
(layout B) the 32 occupied cores lie within the first 48 of the socket's
96 (cores 0-47 and 96-143). The stencil is limited by memory bandwidth,
and ranks spread over a wider span of each socket run it faster. Since then the simulation's `srun` asks for 6 CPUs per rank
(`--cpus-per-task=6`, mask `0-2,192-194`: 3 whole cores with both hardware
threads), which puts the ranks on every third core, spread over all 96
cores of each socket, as in
layout A, without A's job-wide flags (layout S6; `sim_cpus_per_task` in the
generator, test: `test_simulation_ranks_spread_over_all_cores`). Both modes
use it; Paper 1 keeps 3. Strong scaling 4096^3 baseline (simulation only,
no output), one layout per job, the job's first run (as every sweep run
is) and a second run on the same nodes, two jobs per layout, interleaved;
milliseconds per step over 241 steps. "Wall" is rank 0's loop time per
step (`loop_wall_per_step_ms`): it includes the step barriers and the
per-step log line. "Compute" is `timers.compute_step` (stencil plus halo),
mean over ranks, the metric of the sweep's step comparisons; "slowest" is
the slowest rank's compute:

| Nodes | Layout (mask of local rank 0) | Cores occupied of the span, per socket | Wall: first runs; second runs | Compute | Stencil | Halo | Slowest |
|---|---|---|---|---|---|---|---|
| 256 | A, job-wide flags (`0-2`) | 32 of 96 | 194, 171; 196, 182 | 95-96 | 78 | 17-19 | 103-122 |
| 256 | B, until now (`0-1,192`) | 32 of 48 | 119, 120; 113, 115 | 107 | 98 | 8-9 | 110-115 |
| 256 | C4 (`0-1,192-193`) | 32 of 64 | 114, 112; 111, 126 | 95 | 87 | 8-9 | 104-122 |
| 256 | S6, now (`0-2,192-194`) | 32 of 96 | 110, 100; 104, 108 | 86-87 | 78 | 8-9 | 95-100 |
| 1024 | A, job-wide flags | 32 of 96 | 176, 171; 179, 162 | 40-41 | 17 | 23-24 | 54-74 |
| 1024 | B, until now | 32 of 48 | 34, 42; 37, 32 | 25-26 | 22 | 3-4 | 27-33 |
| 1024 | S6, now | 32 of 96 | 33, 35; 32, 36 | 20-21 | 17 | 2-4 | 24-26 |

The sweep's metric alone would have picked A at 256 nodes (compute 95 ms
against B's 107), but A's wall time per step is 1.4 to 1.7 times B's there
and 4 to 5.5 times at 1024 nodes: in A the ranks spend far more time in the
kernel (32-41 ms per step per rank at 256 nodes against 5-10 in B and S6;
52-56 against 3-5 at 1024) and in waiting for a slow rank. That cost comes
with the job-wide flags, not with the placement: A's own masks given
explicitly in a job without them (`--cpus-per-task=6
--cpu-bind=mask_cpu:...`, 256 nodes, two runs on the same nodes as B) ran
at 114 and 110 ms wall, stencil 78 ms, as S6. Core specialization
(`--core-spec`, cores kept for the system) could not be tried: Shaheen
sets `AllowSpecResourcesUsage=no` and the nodes have no `CoreSpecCount`.
Two whole cores per rank (`--cpus-per-task=4`, 128 cores used, layout C4)
puts the stencil between B and S6 (87 ms). At 1024 nodes S6 saves less
than at 256 (wall 34 ms on average against B's 36, both varying by several
ms run to run): each step there also carries about 12 ms of barriers and
log line, and one slow rank per step sets the pace in both B and S6. In
the header jobs, 2 and 1 cores per rank (`--cpus-per-task=2` and `1`) ran
at 137-146 and 197-214 ms wall at 256 nodes. Inline backends get a 6-CPU
mask per rank instead of 3; how their threads use it was not measured here
(baseline runs only). Scripts, run directories and per-run analysis:
`vv-layout-abc` on Shaheen scratch.

**Core 0 and the single slow rank at 1024 nodes** (30 Nov 2026). Every
helper step a job starts with `--overlap` (the telemetry sampler, the
platform probes) gets the node's first CPUs, 0 and 192, whatever it asks
for: Slurm refuses a `--cpu-bind` outside them. That is the core local
rank 0 runs on in both B and S6, and the sampler forks about 20 processes
a second there (`node_sampler.sh`, 1 Hz). Rank 0's stencil is no slower
(+0.2%), but at 1024 nodes some node's rank 0 is interrupted in almost
every step, and the step barrier waits for it. 1024 nodes, strong-scaling
4096^3 baseline, 1500 steps, `--logging-level=WARNING`, launches of 90 to
200 s inside 1024-node jobs, layouts interleaved; milliseconds per step
(wall: rank 0's loop time per step), median over launches (range):

| Layout | Telemetry sampler | Launches | With a slow rank | Wall | Wall, no slow rank | Stencil | Halo | Slowest rank's compute |
|---|---|---|---|---|---|---|---|---|
| B | on (and the rank probe) | 12 | 5 | 45.1 (38.3-56.1) | 42.1 | 22.3 | 3.1 | 28.0 |
| S6 | on | 7 | 1 | 36.8 (32.6-51.8) | 35.7 | 17.4 | 2.6 | 24.1 |
| S6 | on (and the rank probe) | 14 | 1 | 39.2 (36.9-57.0) | 39.0 | 17.4 | 2.8 | 24.2 |
| S6 | stopped | 3 | 1 | 27.5 (25.7-52.3) | 26.6 | 17.4 | 2.5 | 24.0 |
| S6 | fork-free (now) | 6 | 2 | 27.5 (25.3-54.1) | 27.2 | 17.4 | 2.5 | 24.0 |
| S6, rank 0 off core 0 | on | 7 | 1 | 28.6 (25.7-54.2) | 27.6 | 17.4 | 2.5 | 24.0 |
| S6, rank 0 off core 0 | stopped | 3 | 0 | 27.4 (26.7-28.0) | 27.4 | 17.4 | 2.5 | 24.0 |
| S6, rank 0 off core 0 | fork-free | 6 | 1 | 28.9 (25.6-54.3) | 28.6 | 17.4 | 2.5 | 24.0 |
| S6, every CCD's core 0 free | on (6 with the rank probe) | 10 | 1 | 27.6 (25.6-52.5) | 27.4 | 17.4 | 2.5 | 24.2 |

"S6, rank 0 off core 0" is S6 with local rank 0 on cores 1-2 only (4
CPUs); "every CCD's core 0 free" leaves the first core of each 8-core CCD
(cores 0, 24, 48 and 72 of each socket) out of its rank's mask; "the rank
probe" is this study's own per-node probe, which also ran on CPUs 0 and
192. Stopping the sampler, or moving rank 0 off core 0, both bring S6 from
36-39 to 27 ms per step (-26%); with the sampler stopped S6 and S6 with rank
0 moved run alike, so the cost is the sampler on rank 0's core, not other
kernel activity on CPU 0, and not core 0 of the other CCDs. The sampler's
loop now reads every source with shell builtins and forks only `date` (it
was `cut`, `cat`, `awk` and `sleep`, about 20 forks a second; test:
`test_telemetry_sampler_loop_forks_only_date`), and with it S6 runs at
27.2 ms, the same as with no sampler, writing the same columns. That keeps
rank 0's 3 cores for inline rendering: with rank 0 moved to 4 CPUs the
inline Catalyst isosurface was 11% slower per output at 64 nodes (1.15-1.22
s against 1.04-1.08 s, three runs each; Ascent slices unchanged, 0.40 s).
Every sweep run so far had the forking sampler on rank 0's core; at 1024
nodes that added about 9 ms per simulation step in S6 and is part of B's
and A's step times too.

The single slow rank (PLACEMENT.md in the Paper 2 results brief: one rank
2.0-2.7 times slower in almost every step) appeared in 5 of 12 B launches
and in 8 of the 56 S6-family launches here (S6, S6 with rank 0 moved
or every CCD's core 0 free): 42% against 14% of launches, with too few
launches to call the difference certain. A light per-rank probe on
every node (`r2/rankprobe4.py`: every 3 s each rank's CPU, involuntary
context switches, its CPU's average clock, the NUMA nodes and huge-page
share of its anonymous memory, every other thread's CPU time, the node's
corrected memory errors) caught it in 7 launches (9 ranks). Each ran on its
own CPU without preemption (1.3-2.6 involuntary context switches a second, as
every other rank), at the same clock as the rest of its node (3.69 GHz),
with all its anonymous memory on its own NUMA domain, no transparent huge
pages anywhere (Shaheen sets them to `never`), no other thread busy on its
core or 8-core CCD, and no corrected or uncorrected memory errors on the
node. Its CPUs were spread over the node (2, 6, 47, 98, 102, 116, 132,
135, 165), none on the noisy core 0. So it is not the OS, the clock, NUMA
placement, page size or a failing DIMM; what remains is inside the core or
its memory path (cache or DRAM bank conflicts of that launch's physical
pages, for example), which users cannot see without hardware counters
(`perf_event_paranoid` is not readable). The earlier finding of 88
involuntary context switches a second on CPUs 0-23 did not reproduce with
this probe (1.3-1.5 a second on every CPU in both layouts); it came from
the heavier per-thread sampler. S6 also has a mild tail: about 10 of its
65,536 ranks, on different nodes each launch, run their stencil 1.2 times
slower than the median (B: none above 1.06); the slowest rank's compute is
still 24 ms in S6 against 28 ms in B.

**Inline visualization threads** (30 Nov 2026). Inline Catalyst and Ascent
run inside the simulation ranks, and `OMP_PROC_BIND=spread` pins each
rank's thread to the first CPU of its mask at start-up. Threads that are
not OpenMP's inherit that one CPU. Sampling 4 ranks on 2 nodes once a
second (thread count, the CPU each thread last ran on, each thread's
mask) showed that Catalyst's OSPRay and VTK (TBB) pools and llvmpipe's
threads, 4-6 per rank, all had a 1-CPU mask and together used about one
core: inline Catalyst rendered single-threaded, as the Catalyst reader did
before it was unbound ("Catalyst reader performance"). Ascent renders
with OpenMP (Viskores), whose threads get their own places: 3 threads on
3 CPUs. With `OMP_PROC_BIND=false` (and `OMP_NUM_THREADS` and
`LP_NUM_THREADS` set to the rank's 6 CPUs) Catalyst's 18 threads per rank
spread over all 6 CPUs of the mask. In situ time per output, seconds, mean
over ranks, median over outputs 2 to 6 of 101 steps (an output every 20),
two runs per setting in one job on the same nodes, order
B S6 S6u Bu Bu S6u S6 B. "Pinned" is the job's thread environment until
now; "unbound" is `OMP_PROC_BIND=false` with 3 (B) or 6 (S6) threads.
64 nodes are the weak-scaling 2048^3 runs, 256 nodes the strong-scaling
4096^3 runs:

| Nodes | Pipeline | B pinned (until now) | B unbound | S6 pinned | S6 unbound |
|---|---|---|---|---|---|
| 64 | Catalyst slices | 0.99, 1.00 | 0.86, 0.85 | 0.89, 0.88 | **0.62, 0.62** |
| 64 | Catalyst isosurface | 1.88, 1.91 | 1.45, 1.48 | 1.77, 1.78 | **1.04, 1.04** |
| 64 | Ascent slices | 0.56, 0.59 | 0.73, 0.79 | **0.40, 0.41** | 1.12, 1.09 |
| 64 | Ascent volume | 1.13, 1.03 | 1.06, 1.06 | **0.81, 0.81** | 1.08, 1.14 |
| 256 | Catalyst slices | 1.05, 1.05 | 0.96, 0.90 | 0.93, 0.95 | **0.67, 0.66** |
| 256 | Catalyst isosurface | 2.89, 2.86 | 2.17, 2.17 | 2.77, 2.73 | **1.56, 1.54** |
| 256 | Ascent slices | 1.19, 1.26 | 1.64, 1.65 | **0.93, 0.96** | 2.08, 2.95 |
| 256 | Ascent volume | 1.48, 1.45 | 1.48, 1.73 | **1.22, 1.19** | 1.47, 1.50 |

Catalyst gains most from its threads being unbound (isosurface -45% at
both sizes against B pinned); Ascent from S6's 3 whole cores with its
OpenMP threads still bound, and loses when unbound. Two more Ascent
settings at 64 nodes under S6: 3 threads bound `close` to cores (as the
Ascent reader) gave the same as `spread` (slices 0.40, 0.40 s; volume
0.83, 0.80 s), and 6 threads on both hardware threads of the 3 cores were
slower (slices 0.94, 0.93 s; volume 0.94, 1.08 s).

One setting for both backends was tested too, with never more
visualization threads than the rank's 3 physical cores (the intent of the
old `--hint=nomultithread`), under S6, in the same jobs as each backend's
best setting (order best U3 U3c U3c U3 best, two runs each, s per output,
mean of the two):

| Nodes | Pipeline | Per-backend best | U3 | U3c |
|---|---|---|---|---|
| 64 | Catalyst slices | 0.62 | 0.62 (-0%) | 0.65 (+5%) |
| 64 | Catalyst isosurface | 1.06 | 1.07 (+2%) | 1.16 (+10%) |
| 64 | Ascent slices | 0.40 | 0.40 (+1%) | 0.40, 0.86 |
| 64 | Ascent volume | 0.82 | 0.87 (+5.5%) | 1.14 (+39%) |
| 256 | Catalyst slices | 0.65 | 0.69 (+4.7%) | 0.71 (+9%) |
| 256 | Catalyst isosurface | 1.55 | 1.58 (+1.6%) | 1.68 (+8%) |
| 256 | Ascent slices | 0.89 | 0.90 (+1.3%) | 1.08, 2.14 |
| 256 | Ascent volume | 1.18 | 1.25 (+5.8%) | 1.42 (+20%) |

"Per-backend best" is Catalyst unbound with 6 threads and Ascent pinned
with 3 (the settings below). U3 is `OMP_PROC_BIND=false OMP_NUM_THREADS=3
LP_NUM_THREADS=3` on the 6-CPU S6 mask; U3c the same with each rank's
mask cut to its 3 cores' first hardware threads (`--cpu-bind=mask_cpu:`,
no job-wide flags). Thread sampling: under U3 Ascent's 3 threads ran on 3
different cores, but Catalyst's TBB pools still sized themselves from the
6-CPU mask (12 worker threads) and had two threads on sibling hardware
threads in nearly every sample, as in the best setting; only U3c kept
every rank to 3 CPUs on 3 cores, and it was the slowest (the simulation
step also doubled to 204 ms in 3 of the 8 U3c runs at 256 nodes, twice
with Ascent volume and once with the Catalyst isosurface; every other run
had 78 ms stencils and 86-94 ms steps). For Catalyst the
hardware threads help; Ascent already runs one thread per core. U3 stays
within 5% for six of the eight cases but is 5.5-5.8% slower for Ascent
volume at both sizes, so the per-backend settings stay. So the generator sets
`OMP_PROC_BIND=false OMP_NUM_THREADS=6 LP_NUM_THREADS=6` in Paper 2 inline
Catalyst jobs (`INLINE_CATALYST_ENV`, test:
`test_inline_catalyst_threads_use_the_rank_mask`) and keeps the pinned
environment for Ascent; images are bit-identical across all four Catalyst
settings. The simulation's stencil time is the same pinned or unbound
under S6 (36.1-36.2 ms at 64 nodes, 77.9-78.5 ms at 256); unbound under B,
where the masks of neighbouring ranks share cores, the simulation step
rose by 10 ms at 64 nodes and 25 ms at 256, which is one more reason for
S6. The inline costs the sweep recorded with layout B (pinned) overstate
the per-output time against this setting by about 1.6 times for Catalyst
slices, 1.8 times for the Catalyst isosurface, 1.3 to 1.4 times for Ascent
slices and 1.2 to 1.3 times for Ascent volume. Runs made with layout A
pinned Catalyst's threads to one CPU in the same way; A's Ascent threads
had 3 whole cores, as in S6 (not measured here).
With it each inline rank renders on 3 cores and a node's 64 ranks use all
192, as each in transit reader rank uses its 24 cores (48 threads) and a
staging node's 8 ranks all 192: both sides render with a whole node per
node. Scripts and per-run results: `vv-layout-abc/r2` on Shaheen scratch.

**Tiled rendering is off** (Ascent 0.9.6, 20 Nov 2026). Ascent 0.9.6
renders in 1024 x 1024 tiles by default; 0.9.5 did not tile. At our
2048 x 2048 images tiling only costs time, so every Paper 2 Ascent render
(slices, volume, isosurface) sets `tiled_rendering: "false"`
(`ASCENT_TILED_RENDERING` in the generator; `--ascent-tiled-rendering`
turns tiling back on for A/B runs), and the run's settings record
it as `ascent_tiled_rendering` (`settings-stage.json` in transit,
`settings.json` inline, and so in the reader's and simulation's
`metadata.json`, and the corpus index's `ascent_tiled_rendering` column),
so tiled and untiled runs can be told apart. Paper 1's
templates stay as they ran (#71). The key needs Ascent 0.9.6; regenerating
into a results directory written before it stops with an error, so use a
new `--results-dir`. Reader `total_step` in seconds, two runs
per arm, shuffled; 64 + 4 nodes with slab, planes read and no SMT, the
larger runs with the current defaults (brick, plane exchange, SMT):

| Nodes | Pipeline | 0.9.5 | 0.9.6 tiled (default) | 0.9.6 untiled |
|---|---|---|---|---|
| 64 + 4 | Slices | 3.02 | 3.42 | 3.02 |
| 64 + 4 | Volume | 3.06 | 3.09 | 3.08 |
| 64 + 4 | Isosurface | 6.43 | 10.68 | 6.09 |
| 512 + 32 | Slices | | 3.11 | 2.89 |
| 512 + 32 | Volume | | 2.80 | 2.82 |
| 512 + 32 | Isosurface | | 10.08 | 5.59 |
| 1024 + 64 | Slices | | 1.73 | 1.60 |
| 1024 + 64 | Volume | | 1.58 | 1.58 |
| 1024 + 64 | Isosurface | | 5.14 | 2.90 |

The cost is all in rendering on each rank. The isosurface's
`exec_main_scene` (render plus composite, `--ascent-timings`), mean / max
over ranks, falls from 6.05 / 6.36 to 1.58 / 1.89 s at 512 + 32 nodes and
from 3.04 / 3.33 to 0.82 / 1.11 s at 1024 + 64; the contour is unchanged.
The gap between the slowest rank and the mean, where compositing and
waiting show up, is the same with and without tiles (0.31 s at 512 + 32,
0.29 s at 1024 + 64), so compositing is unchanged and tiling makes each
rank's local render 3.7 to 3.8 times slower. Images: tiled and untiled
frames differ in about 420 pixels per 2048^2 slice frame and 1,170 per
isosurface frame, all on silhouette edges (not tile seams), the same at
both scales; volume frames are unaffected. Each setting reproduces its own
frames run to run. Untiled 0.9.6 slices are bit-identical to 0.9.5; 0.9.6
volume frames differ from 0.9.5 in 50 to 125 pixels because 0.9.6 fixes
0.9.5's speckle bug (stray pixels with blue 0).

**Isosurface at 256 + 16 nodes runs out of memory**, before and after:
each reader holds 4.4 GB per field, and the contour of a surface that fills
the domain needs more than a node's 370 GB across 8 readers. The same
holds for any 4096^3 isosurface with 16 staging nodes. Either use more
staging nodes for that size (32, as at 512 + 32, keeps 2.2 GB per reader)
or drop it from the matrix.

## After the runs
Each run's job first saves its own batch script as `<results>/<id>_job.sbat`
and the job-wide network, allocator and Mesa settings it exported (`FI_*`,
`CM_*`, `MALLOC_*`, `MPICH_*`, `Sst_*`, `ADIOS2_*`, `GALLIUM_*`, `LP_*`) as
`<results>/<id>_env.txt`, so runs made with different settings can be told
apart. Thread settings are not in that file because each `srun` sets its
own (the in transit reader has 24 cores per rank, bound for Ascent and
unbound for Catalyst; the simulation 3); read them from the saved script.

Before the run starts, its job submits a one-node job, `reduce.sbat` in the
run directory, held until the run's job ends however it ends (Slurm
`--dependency=afterany`); the run's nodes are released as soon as it ends
(reducing tens of thousands of per-rank files on a 1088-node allocation
used to keep it idle for minutes, once for over half an hour, #72). Until
24 Nov 2026 the job submitted the reduction as its last step, so a job that
was killed (node failure, time limit, cancel) never did, and its output
stayed on disk: a 3072-node ADIOS2 data run lost a node 12 minutes in and
left 3 TB. Now the reduction, and with it the data cleanup below, runs for
those too; its summary of a killed run is partial, and the run's Slurm log
(no `Run exit status` line) still marks it as failed. If the early
submission fails, the job tries again at its end. A run that is resubmitted
before an earlier, killed job's reduction has run must not lose its output
to that reduction's cleanup: each run job writes its ID to
`<run>/run_job.txt` when it starts, and a reduction for any other job finds
that and does nothing; a reduction already running holds `reduce.lock`, and
the new run waits for it (at most an hour). `orchestrate.py --clean` also
cancels the run's queued reductions. The reduction job writes
`reduce-<jobid>.out` and produces:

* `<results>/<id>_writer.csv`, from the newest run directory under `perf/`,
  with that run's `metadata.json` and `summary.json` copied beside it as
  `<id>_metadata.json` and `<id>_summary.json`;
* `<results>/<id>_reader.csv`, from `reader_timers/` (in transit runs);
* both CSVs have per-step mean, min, max, 25th and 75th percentile for
  every timer and counter the logs hold: the reader's `ADIOS_Wait` (its
  BeginStep), `ADIOS_EndStep`, `Blueprint_Time` and `Vis_Time`, the
  writer's `io` (BeginStep, Put and EndStep), `halo` and counters
  (`c_<name>`). Summaries reduced before this was added hold only the
  writer's five timers; re-run `reduce_timers.py` on the archived
  `reader_timers.tar.gz` to get the rest;
* `<results>/<id>_catalyst.csv`, from `catalyst_timers/` (in transit
  Catalyst runs; see "Catalyst reader performance");
* `<results>/<id>_ascent.csv`, from `ascent_images_<run job>.txt` in the run
  directory (Ascent render runs, inline and in transit; one file per job, which
  stays there): per step, `png_write`, the time to encode and write
  the step's images, the same scope as `png_write` in `<id>_catalyst.csv`
  plus Ascent's conversion to 8 bits (a few percent of the encode), and its
  two parts. Empty for an Ascent without the image-times patch
  ("Building Ascent"); not written if the job could not make the `.txt` file
  (its log then has a `WARNING`, and the run renders as usual);
* `perf/`, `reader_timers/` and `catalyst_timers/` are then compressed to
  `.tar.gz`, to save inodes.
* every Paper 2 data run writes every output step, inline and in transit
  (only Paper 1's inline data runs keep `overwrite_last_step`, as that paper
  did). Overwriting replaces the previous step's files, which made the
  Catalyst write 63% slower per step in a 64+4 A/B (Ascent +2.4%, 24 Nov
  2026), so inline and in transit data runs must not differ in it;
* for runs whose output is one file per simulation rank (Catalyst and
  Ascent data runs, inline and in transit, and the baselines), the run's
  `data/` is deleted first, after its file count and bytes are written to
  `<results>/<id>_data_output.json`. A 3328-node Catalyst data run left
  213,025 files (one per rank), and the data runs of one sweep would fill
  the 2M-inode `/scratch` quota on their own (22 Nov 2026). The write cost
  is in the timers; the output itself is not read afterwards. ADIOS2 data
  runs get the same treatment: few files, but full fields (one 3072 + 192 in
  transit run wrote 12 TB, nearly filling the 31 TiB quota, 23 Nov 2026).
  Render images and the initialisations' checkpoints are kept. Ascent's data
  output is written in the run directory itself (`ascent_data.cycle_*` and
  its `.root`), outside `data/`, so until 24 Nov 2026 this cleanup missed it
  (about 5 TB of the sweep). It now records and deletes those as well; the
  record says `"scope": "data+ascent"`, and a record written before (without
  it) has Ascent's leftover output added to it before that is deleted. A
  run's `reduce.sbat` holds the cleanup it was generated with: regenerate
  the results directory before resubmitting the reduction of a run made
  earlier, or its Ascent output stays. Resubmit it with the run's own job
  ID (not a reduction's), `sbatch --export=ALL,RUN_JOB_ID=<run job>
  <run>/reduce.sbat`: without it, a run that already has a record keeps
  its output (and a run with a `run_job.txt` is not reduced at all).

`large-runs/audit_runs.py --results-dir <results>` lists runs that are missing, failed
(time limit, out of memory, crash) or still running. If a run's reduction
job could not be submitted, its Slurm log says `REDUCE_SUBMIT_FAILED`
(`grep -l REDUCE_SUBMIT_FAILED <results>/*/slurm-*.out`); if it was
submitted but failed, check `<run>/reduce-*.out`. Either way, reduce the run
again.

**Reducing a run again.** `sbatch --export=ALL,RUN_JOB_ID=<run job>
<run>/reduce.sbat` redoes a run's reduction, for any experiment (`xport_*`,
`scale_*` or `paper2_*`); it first restores `perf/`, `reader_timers/` and
`catalyst_timers/` from their `.tar.gz` if an earlier reduction archived them.
`<run job>` is the job in `<run>/run_job.txt`, the last one that took the
directory. Wait until it has left the queue. Then, if its Slurm log has no
`PHASE run_start` line, it measured nothing: the results are an earlier job's,
and a reduction with this ID would clear them. (An empty `run_job.txt` is from
a job that stopped right there.) To reduce that earlier job instead, the last
one whose log has the line, write its ID to `run_job.txt` and pass it. If its
timers were set aside, first put them back as directories: rename
`<dir>.before<later job>.<time>` to `<dir>`, and unpack `<dir>.job<its
ID>.tar.gz` with `tar -xzf` in `<run>`.
Without `RUN_JOB_ID` the reduction stops and names the last job; only a run
from before `run_job.txt` is reduced without it.

Only one reduction of a run runs at a time (`<run>/reduce.lock`); a reduction
killed at its time limit leaves the lock behind, so remove it by hand before
rerunning.
`large-runs/reduce.sh` covers only the `paper2_*` runs: it reduces each one's
newest `perf/` run again into `summary_<run ID without paper2_>.csv`, and
`large-runs/scalability_plotting.py` plots those: every size found, the median
of a run's repeats, and the writer's set-up time (Catalyst's start-up) as a
part of its own, since it is not in `total_step`. The breakdown and the time
per step show one repeat instead, the one with the median loop time or, of an
even number, the faster of the middle two, so a bar without its set-up part
can be lower than the median in the scaling plots. The plots stop if the runs
differ in their number of steps. The extra run of `--counters` is left out,
and a run where a rank did not log every step is reported as failed. A run
whose `perf/` was archived is reported as failed, so restore that first:
`tar -xzf <run>/perf.tar.gz -C <run>`.

## Run catalog (#253)

A sweep rerun moves the earlier results of a run into a subdirectory
(`layout-B/`, `pre-adios52de/` and others), and two install paths were
symlinks whose targets were changed in place on 29 Nov 2026, so `ldd` prints
one path for different builds. `run_catalog.py` lists every attempt, the
set-aside ones included, with its software stack, launch layout, exit status
and whether its numbers are still valid. It reads the run folders only.

```bash
cd Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts
python3 run_catalog.py --help-registry          # the registry format
python3 run_catalog.py --registry <sweep>/registry.json \
    --db <sweep>/catalog.sqlite --csv <sweep>/catalog.csv <sweep>/runs
python3 run_catalog.py --db <sweep>/catalog.sqlite --query stacks
python3 run_catalog.py --db <sweep>/catalog.sqlite --query valid-current
python3 run_catalog.py --db <sweep>/catalog.sqlite \
    --sql "select attempt_id, status, stack_name, issues from attempts where id like 'paper2_strong_N1024%'"
```

* **Attempt**: one job's results. The current one is `<run>`; a set-aside
  one is `<run>@<subdirectory>` with `superseded` = 1.
* **Status**: `completed` only with "Run exit status: 0" in the job output;
  otherwise `failed`, `no_status`, `no_output` or `not_run`.
* **Stack**: the components resolved from `ldd`, the Catalyst library, the
  OpenMP runtimes, the Darshan preload and the module list. The registry maps
  each library directory to a named build, with a timeline by start time for
  a path swapped in place; a directory it does not know is kept as found and
  listed by `--query unregistered`.
* **Layout**: how the job was launched (CPUs per task, thread settings,
  sampler, fixed addresses, a staged Catalyst, `--counters`). Compare timings
  only between runs with the same `stack_id` and `layout_id`.
* **Issues**: registry conditions on components, layout, settings, nodes or
  run id, each with an effect: `invalid` (the numbers cannot be used),
  `biased` (usable with a caveat) or `note`. `valid` = completed and no
  `invalid` issue.

Building the catalog of a 2,900-attempt sweep takes about 30 minutes on
/scratch (it reads every run folder); run it in the daytime. The sweep's
registry stays beside the sweep, not in the repository.

`run_manifest.py` writes a `run.json` for one run before it starts (about
1 s): the programs' sha256, every library's path, real path, size, mtime and
inode, the nearest `build-provenance.json`, settings, Slurm, environment and
modules, and a stack id that changes when a library behind a symlink is
swapped. It never fails the job. Common fields use Adiak's key names.

```bash
python3 run_manifest.py --out <run>/run.json --run-id <run> \
    --exe sim=<gray-scott> --exe reader=<reader> --settings <run>/settings.json
```

## Lessons from Shaheen III at scale

**MPMD jobs overlap unless told not to.** For `srun sim : reader`, Slurm
packs tasks as densely as it can, and without explicit settings it puts the
reader ranks on the simulation's nodes. The simulation plus a VTK-m render
then runs out of memory. Give each side `--exclusive`, `--nodes`,
`--ntasks-per-node` and `--cpus-per-task`; the generator does.

**VTK-m indexes with 32-bit integers.** With one reader rank per node the
local partition grew to 4.36 billion points per rank, past 2^31, and
contouring crashed with SIGSEGV. Keep points per rank under 2.1 billion,
without so many ranks that the per-rank VTK-m overhead fills the node's
memory. The generator uses 8 reader ranks of 24 threads per staging node.

**Connection storms.** At 512 simulation nodes and 32 or more staging nodes,
SST builds a peer-to-peer mesh across about 33,000 ranks. The Slingshot NIC's
queues (PTEs) and memory registration caches can be exhausted by that many
simultaneous connections, and pinned zero-copy memory makes it worse. An
overloaded NIC, or a rank killed by out-of-memory during the handshake,
shows up as `PERM_VIOLATION` or `PTLTE_NOT_FOUND` errors on many ranks.

**Fan-in.** With 32,768 simulation tasks sending to 256 staging tasks
(128:1), the staging side dropped connections and segfaulted in
`CP_sendToPeer`. Keep the ratio of tasks at 16:1 to 32:1 (1,024 to 2,048
staging tasks for that case). The ratios in the generator's transit
configurations are node ratios: with 64 simulation ranks and 8 reader
ranks per node, 16:1 in nodes is 128:1 in tasks. #72 measures which ratio
holds up.

**SST data plane.** At about 32,768 tasks, SST over the MPI data plane
overwhelmed the control plane with connection requests, so the generator
uses RDMA for in transit runs. #72 retests MPI against RDMA with the current
launch setup.

**Timeouts.** The reader waits `sst_open_timeout_s` seconds (default 600)
for the stream to open (#78): ADIOS2's default of 60 s ran out while the
simulation read a multi-terabyte checkpoint. `OpenTimeoutSecs` is SST's only
timeout; there is no `ControlTimeoutSecs`. A shutdown that hangs in SST's
RDMA teardown is bounded by `teardown_timeout_s` (#75).

**Reader parameters.** Until 14 Nov 2026 the reader built ADIOS2 with no
XML, so `ControlModule=epoll` reached the writers only and every reader ran
on `select()`. That was harmless while each reader stayed under 1024 writer
connections, but a slab reader at 262144:2048 reaches at least 4096 writers
and would hang as the reproducer did (ADIOS2 #5272). The generated XML now
has an `AnalysisInput` block with `ControlModule=epoll` and the data plane,
which the reader loads; its rank 0 prints the parameters in use. Runs
before that date had readers on `select()`.

**Reader decomposition: brick is the default (16 Nov 2026).** Each in
transit reader reads a 3D brick aligned with the simulation's blocks
(`--reader-decomposition brick`, now the default) instead of a slab along
the slowest axis (`--reader-decomposition slab`, the old default and the
layout of every earlier run). At 262144 writers and 2048 readers a brick
owns 128 writer blocks (4 x 4 x 8); a slab takes pieces of at least 4096.
Each piece also holds its neighbour's first plane on every axis where it is
not the last, so the pieces meet; the reader now takes those planes from
the neighbouring readers over MPI (`--reader-shared-planes exchange`, the
default) instead of from the writers (`read`, the old way).

How it got here, all on the f128 and Paper 2 jobs:

1. *Brick looked no better (15 Nov, planes read from the writers).* At
   64 + 4 nodes the two took the same time per Ascent step (7.7 s slab,
   7.8 s brick): brick rendered faster but spent longer in `EndStep`.
2. *The read was the cost.* With the readonly reader (no visualization) at
   64 + 4, `EndStep` was 2.08 s slab and 2.80 s brick: 0.73 s per step of
   pure transport. A brick's shared planes on the x and y faces are strided
   in the writer blocks; a slab's are contiguous.
3. *Exchanging the planes removes it.* Reading only the owned box and
   taking the planes from the neighbouring readers (16 Nov, 2 runs per arm,
   one shuffled batch), seconds per reader step:

   | Reader | Planes | Step | `EndStep` | `Halo_Exchange` |
   |---|---|---|---|---|
   | readonly, slab | read | 2.08 | 2.08 | 0 |
   | readonly, slab | exchange | 2.06 | 2.04 | 0.018 |
   | readonly, brick | read | 2.80 | 2.80 | 0 |
   | readonly, brick | exchange | 2.09 | 2.06 | 0.026 |
   | Ascent slices, slab | read | 3.09 | 2.06 | 0 |
   | Ascent slices, slab | exchange | 3.03 | 2.03 | 0.041 |
   | Ascent slices, brick | read | 3.48 | 2.89 | 0 |
   | Ascent slices, brick | exchange | 2.77 | 2.17 | 0.029 |

4. *Brick then wins at every size, on every pipeline, for both backends.*
   Both with exchange (16 Nov; 512 + 32: 2 runs per arm, concurrent;
   1024 + 64: 1 run per arm), total seconds per reader step, slab -> brick:

   | Nodes | Backend | Slices | Volume | Isosurface |
   |---|---|---|---|---|
   | 512 + 32 | Ascent | 4.10 -> 2.85 | 2.98 -> 2.86 | 7.91 -> 6.69 |
   | 512 + 32 | Catalyst | 6.21 -> 3.09 | 2.91 -> 2.85 | out of memory -> 20.35 |
   | 1024 + 64 | Ascent | 2.95 -> 1.57 | 1.78 -> 1.66 | 4.71 -> 3.90 |
   | 1024 + 64 | Catalyst | 5.18 -> 1.79 | 2.05 -> 1.61 | not run |

   `EndStep` is now the same for both (2.18-2.27 s at 512 + 32, 1.09-1.17 s
   at 1024 + 64). `Halo_Exchange` is 0.016-0.03 s for a brick and
   0.07-0.24 s for a slab, whose shared plane is a whole 4096^2 plane.
   Against planes read from the writers, a brick's `EndStep` at 1024 + 64
   drops from 1.47-1.54 s to 1.13-1.17 s. The Catalyst isosurface at
   512 + 32, out of memory with slabs (33-34 GB per rank peak, both runs),
   fits with bricks, so every cell of the matrix runs for both backends.

The images: brick with exchange and brick with planes read are identical
(0 to 12 pixels). Slab and brick differ only in the speckle of Ascent's
volume rendering (where the rays sample), with no seams; brick volume
images are stable across node counts (32 pixels between 512 + 32 and
1024 + 64), slab images are not (6768 pixels).

What this shows: how the readers divide the data matters as much as how
fast the transport is. A brick lines each reader up with whole writer
blocks, so each reader talks to fewer writers and renders a compact
piece, but only once nothing forces the transport to fetch scattered
data. A single plane per face, read from the writers, cost more than the
whole rendering gain; moved to a reader-to-reader exchange it costs
about 0.03 s, and brick becomes the faster layout everywhere we measured
(up to 2.9 times faster for Catalyst slices at 1024 + 64), with less
memory per reader.

The experiment IDs do not include the decomposition or the plane setting,
so generate each combination into its own `--results-dir`; the generator
refuses to regenerate an in transit run with different settings, and
settings written before an option existed count as slab and `read`.

**Other engines and transports.** SST over WAN (TCP) needs
`ControlModule=select`; with `epoll` it aborts at once. SSC uses MPI
one-sided communication and is fast, but with ADIOS2 created on a split
communicator (not `MPI_COMM_WORLD`) the writers and readers never see each
other and the job hangs.

**Telemetry.** `generate_experiments.py --telemetry` (off by default)
records, for every run:

* `node_sampler.sh`, one task per node started with `srun --overlap` just
  before the run: Cray `pm_counters` (node, CPU and memory power and
  cumulative energy, CPU temperatures), `/proc` CPU ticks, available memory
  and load, and the Slingshot NIC's sent and received bytes and its NACK
  and retry counters, at 1 Hz, in `telemetry/<job id>/nodes/<host>.csv` (one directory per job, so a
  resubmitted run never mixes samples with an earlier job's).
  Its wait is Bash's `read -t`, whose timer can get lost; a helper then ends
  the wait within a minute, so each loss costs a node at most a minute of
  samples. The summary records the longest gap between samples
  (`sample_gap_max_s`) and names the nodes whose samples stop before the run
  does, with the seconds missing (`nodes_ended_early`; without a
  `PHASE run_end`, as in a killed job, over 5 s before the median node's).
  The corpus index has the gap and the number of such nodes. The summaries
  of 2058 runs, checked on 30 Dec 2026, showed no node that had stopped for
  good this way.
  The sampler step runs with `--network=no_vni --mpi=none`: with Slurm's
  defaults it was given Slingshot network resources and a PMI wire-up it
  does not use, and MPI_Init in the run's own step then failed on some
  nodes (`fi_getinfo() failed ... No data available`). Both 1920 + 128 node
  sweep runs and one 64 + 4 run were lost that way. All of it is
  readable without privileges. Shaheen's CPU nodes have one NIC each
  (`cxi0`). On 2 nodes, a step using every core ran no slower with the
  sampler beside it (2.725 s per task alone, 2.75 s with it, 2.745 s alone
  again) and started without waiting.
* An environment snapshot: the job's settings variables, `module list`,
  `ldd` of both binaries, the source revision and `scontrol show job`.
* The platform and the network, before the run (`node_platform.sh`):
  * one line per node in `platform_nodes.txt`: kernel, CPU frequency
    driver, governor, boost and maximum, CPU count, NUMA nodes, memory,
    huge pages, 1-minute load, NVIDIA driver, NIC firmware, link speed and
    state; a node that differs from the rest shows up there;
  * the full detail of one node in `platform.txt`: `lscpu`, `numactl -H`,
    `cxi_stat`, OS release, `fi_info --version`, Slurm's version and the
    kernel command line;
  * `scontrol show topology` in `topology.txt`: Slurm's network tree. On
    Shaheen III that is 288 leaf switches of 16 nodes (named by hardware
    location, `x1005c0r3`) and 18 dragonfly groups of 256 nodes
    (`group4` is cabinet x1005, nid00001 to nid00256); traffic between
    groups crosses the global links that every job shares.

  The reduction copies them beside the results as `<id>_tel_platform*.txt`
  and `<id>_tel_topology.txt`. Each probe is limited to 120 s; the probes add
  two Slurm steps before the run, so the in transit run is step 3 (3+0 the
  simulation, 3+1 the reader).
* When a resubmitted job's reduction finds results from an earlier job, it
  clears that job's exports and keeps its archives as
  `<dir>.job<old job>.tar.gz`; a run also sets aside timer directories an
  earlier job left unreduced as `<dir>.before<job>`. Nothing reads either
  afterwards, but reducing the earlier job again needs them ("Reducing a run
  again"): delete them by hand when no longer wanted.
* `SLURM_ACCTG_FREQ=task=30,energy=30`, so steps get memory and energy
  figures (Shaheen samples every 600 s by default).
* Darshan 3.4.7 (`build-darshan.sh <software dir>`; Shaheen has no Darshan
  module), preloaded only into the run's own `srun` commands: every file
  read and write, through POSIX, MPI-IO and STDIO, with Lustre striping, in
  `telemetry/<job id>/darshan/`. It does not see SST's network transfers,
  which the NIC counters cover. On the 64 + 4 node f128 Ascent run it logged
  the 2048^3 checkpoint restart (137 GB read, about 37000 opens) and the
  images and logs (200 MB written), and reader steps took 4.75 and 5.44 s
  with it against 5.28 s without. `--no-darshan` leaves it out.
* Cray MPICH's NIC counter summary for the run's MPI traffic
  (`MPICH_OFI_CXI_COUNTER_REPORT=2`): minimum, mean and maximum over the
  job's NICs of traffic, pauses, NACKs and cache behaviour, printed when MPI
  finalizes and saved by the reduction.
* Added for the final Paper 2 rerun (#254). The costs were measured on
  8 Dec 2026 on 8 + 4 and 8 node runs, three repeats each, as the arm's
  median step time divided by the median without it for the same
  configuration (`investigations/perf-provenance-review-2026-12-08.md`,
  added by #259):
  * The sampler also reads the job's cgroup tree, which Slurm leaves
    readable: per Slurm step, every second, `memory.current`, anon, file and
    shmem bytes, CPU time and task count, in `nodes/cgroup/<host>.steps.csv`;
    every 5 s, each rank's `memory.peak` (Slurm's `task_special` cgroup is
    skipped) in
    `nodes/cgroup/<host>.taskpeak.csv`. Unlike sacct this covers the in
    transit reader. They sit in a subdirectory so `nodes/*.csv` is still
    one file per node. The NIC columns add the pause and link-level retry
    counters (`hni_pause_*`, `hni_llr_*`). Step times with it were 0.999x
    (simulation) and 1.005x (reader) those without; the sampler's own CPU
    went from 47 to 85 CPU-s per 14-minute, 12-node job, about 0.4% of one
    core per node.
  * `run.json` (`run_manifest.py`, #253) before the run, without Darshan
    preloaded: each program's and library's real path, size, mtime and
    inode, sha256 of the programs, the job script, the generator and the
    sampler, each install's `build-provenance.json`, and a stack id.
  * A storage probe (`job_storage_probe.py`, the regression suite's
    `Testing/storage_probe.py`) at the start and the end of the job:
    metadata, an uncached 4 MiB read and a 64 KiB fsync'd write on /scratch,
    and a listing and read in the ParaView install, in milliseconds
    (`storage_start.json`, `storage_end.json`).
  * An idle baseline: `--idle-baseline-s` seconds of the sampler alone
    before the run (default 30 up to 64 nodes and 10 above; 0 leaves it
    out), between `PHASE idle_start` and `PHASE idle_end`. Every
    `--telemetry` job, with or without the idle span, waits (at most 60 s)
    until each node's sampler has samples before it goes on, and the
    sampler runs on 2 s past `PHASE run_end`, so the run phase lies inside
    every node's samples. Over 12 nodes on 8 Dec 2026 the first 10 s
    gave 0.989x and 1.005x the 30 s mean node power (two runs); at 4096
    nodes 30 s costs 34 node-hours a job, 10 s 11. `<id>_telemetry.json` then has `phases`: the
    energy of `idle` and of `run` (`run_start` to `run_end`), from each
    node's cumulative pm_counters interpolated at the marker times and
    summed over nodes, with the mean power per node; and `cgroup_steps`,
    the per step memory peaks and the CPU seconds between each node's first
    and last sample (`cpu_s_sampled`), summed only when every node sacct
    lists for the step has samples.
  * Inline Catalyst runs log ParaView's stage timers on rank 0
    (`GS_CATALYST_TIMERS_RANKS=0`), as the in transit reader already did on
    every rank, so `<id>_catalyst.csv` has `png_write` apart from the render.
  * The reduction splits a Darshan log by program
    (`darshan_by_program.py`, `<log>.by_program.json`): an MPMD launch is
    one MPI job and one log for both programs (nprocs = simulation + reader
    ranks), and ranks below the simulation's count are the simulation.
    Records Darshan reduced over all ranks stay under `shared`.
  * `--counters` adds one more repeat per run (`_r04` with `--repeats 3`)
    with `perf stat` around every rank (`perf_rank_wrap.sh`: user-mode
    cycles, instructions, DRAM fills, FP operations, L2 misses and CPU
    time; files in a private directory on node-local /tmp, used only if
    it is the job user's own and not a symlink, one tar per node in
    `counters/` (a killed job leaves its files to the site's Slurm
    epilog, which empties `/tmp` after every job),
    summed per program in `<id>_counters.json`) and Darshan's DXT trace.
    Off by default and never on the timed repeats: with perf the simulation
    step was 0.997x and the reader step 1.011x those without, inline
    Catalyst execute 1.05x (inside the spread of the runs without), and DXT
    made the reader step 3.7% longer than without it.

The run's job passes its ID to the reduction job (`RUN_JOB_ID`; to rerun a
reduction by hand, `sbatch --export=ALL,RUN_JOB_ID=<run job> reduce.sbat`),
which then saves `sacct` for every step (`<id>_sacct.txt`), the Darshan
logs and their `darshan-parser` totals (`<id>_darshan/`), the MPICH counter
summary (`<id>_mpich_cxi_summary.txt`), the job they belong to
(`<id>_tel_job.txt`: a reduction of another job of the same experiment
removes all of these first),
writes `<id>_telemetry.json` (energy per run and per step's nodes, mean
power, CPU use, NIC bytes and retries) and archives the per-node samples.
An in transit run is one heterogeneous step: `.1+0` is the simulation and
`.1+1` the reader. Slurm reports no CPU or energy for the reader component,
so the sampled figures are the only ones for its nodes. On the 64 + 4 node
f128 Ascent run the simulation's nodes sampled 1.47 MJ against sacct's
1.54 MJ (its window is slightly longer), and the reader's 4 nodes 72.7 kJ
against sacct's 0. Prefer the sampled energy: sacct polls energy every 30 s
here, and on the 256 + 16 node `readonly` sweep run it gave the simulation
step 9.66 MJ against 13.06 MJ sampled, and the sampler's own step 0. CPU use
is a fraction of all hardware threads, including the second thread of each
core that the jobs leave idle.

**Corpus index.** `2026-WOIV-scripts/corpus_index.py <out prefix>
<results dir> ...` writes one row per run (any `<id>_job.sbat`) to
`<out prefix>.csv` and `.jsonl`: what was run (nodes, ranks, backends,
grid, decomposition, ADIOS2 version, build), headline numbers (simulation
and reader step times over steps 1 and up, the writer's io, the reader's
wait (BeginStep), EndStep, build and vis times, sampled energy and power, Darshan bytes) and the path of every
artifact. Provenance and placement columns:

* `sim_git_commit`, `sim_git_describe`, `reader_git_commit`: the commit
  each program was built from. Builds from `git archive` (as on Shaheen)
  get it from `cmake/git_archive_commit.txt`, which `git archive` fills in;
  a tree copied another way can set `GS_SOURCE_COMMIT` when it is built.
  Builds before this was added say `unknown`. An exported tree cannot tell
  that a file was changed after the export, so never patch one in place
  (copying a single file over it, say): export again with `git archive`, or
  the build will claim a commit it does not hold.
* `adios2_library`: the ADIOS2 library the simulation actually loaded (its
  install directory names the build, for example the 653c9e3 commit).
* `platform_*`: rank 0's node (kernel, OS, CPU governor and boost, NUMA
  nodes, memory, NVIDIA driver, load at start, whether the job owned its
  nodes), and from `platform_nodes.txt` how many nodes were listed, how many
  distinct platforms they have (1 when every node matches; load is left
  out), the NIC firmware versions seen and the highest node load at start
  (`platform_max_load_1min`: a node another job was using shows up there).
* `placement_*`: from the job's node list, the simulation's hostnames and
  the topology, the dragonfly groups and leaf switches the simulation and
  the readers span, and how many groups they share. For runs from before
  the topology capture, pass a saved topology: `corpus_index.py --topology
  topology-20261116.txt ...` (`/scratch/kressjm/vv-telemetry` has one). The
  node lists of past runs are in their telemetry, so their placement can be
  rebuilt; the 2816 + 128 sweep runs, for example, spread the simulation
  over 16 to 18 of the 18 groups and the 128 reader nodes over 1 group and
  9 switches.
 Missing inputs leave their columns empty. The reduction of a
large run can take a while: 65536 per-rank timer files took over 54
minutes, so the reduction job's limit is 4 hours.

**glibc mmap threshold.** Every generated job exports
`MALLOC_MMAP_THRESHOLD_=33554432`. That fixes the size at which glibc serves
an allocation with mmap at its 32 MiB maximum, where by default it moves as
the program frees large blocks. ADIOS2 2.13.0-rc1 made the reader's SST
RDMA step slower: 9.0 s instead of 7.2 s for the 64 + 4 node f128 Ascent
job (12 Nov 2026). Reverting one commit (c76c0ae40) removes the slowdown,
and so does this setting, with the commit in place. A 64 times larger
libfabric registration cache (`FI_MR_CACHE_MAX_COUNT`) does not.

| Build | Default | Threshold fixed |
|---|---|---|
| 2.13.0-rc1 | 9.02 s | 7.19, 7.09, 7.22 s |
| rc1 with c76c0ae40 reverted | 7.16 s | 7.12 s |
| 2.12.0 | 7.07 s | 7.25 s |

None of that commit's code runs for our reads: each reader's slab covers
whole writer blocks in the two fast dimensions, so no request has gaps
and the new per-run table is never built. (A `brick` reader, below, is
different. Its owned box lines up with writer blocks when every reader
boundary falls on a writer boundary. `L` dividing evenly by both rank counts
is enough but not needed: at `L` = 66 four writers split an axis at 17, 34
and 50 and two readers at 33 (no match), while at `L` = 67 four writers
split at 17, 34 and 51 and two readers at 34 (a match). Even then, the plane it reads from each
neighbour cuts into the next writer blocks in the fast dimensions, so at
4096^3 with 262144 writers and 2048 readers an interior brick owns 4 x 4 x 8
blocks but requests parts of 5 x 5 x 9. Its requests can have gaps, and that
code may run.) What the commit changes for us
is the size of ADIOS2's internal read request, from 96 to 120 bytes (one
added member). The revert with an unused 24 byte member put back is as
slow as rc1 (9.08 and 9.56 s, against 8.93 s for rc1 and 7.39 s for the
revert that day). So the slowdown follows the memory layout, not any
added work, which is why fixing the allocator's threshold cures it.

The extra time is in the reader's calls to the Slingshot driver
(`/dev/cxi0`): 10.7 s on rc1, 3.4 s with the threshold fixed, 1.7 s with the
revert. The number of calls stays about 7,000 on rc1 either way (2,700 with
the revert), so it is the cost of each call that drops. A standalone SST
reader making the same requests does not slow down, so the miniapp's other
allocations (meshes, rendering) are probably part of it. With 2.12.0, which
the runs use now, runs with and without the setting are within run to run
spread (7.11 and 7.43 s in two earlier default runs). Keep the setting
until ADIOS2 explains or removes the sensitivity, then measure again
before removing it.

**Errors from every rank.** A reader rank that threw used to print nothing,
because only world rank 0 printed and in an MPMD job that is a simulation
rank. Both programs now print fatal errors from every rank (#78).

**Slurm job end.** `--wait=N` ends the whole step N seconds after its first
task exits, which can kill readers still writing. `--wait=0` means no
limit. Without `--wait`, Slurm uses `SLURM_WAIT` from the environment if
set, else the site's `WaitTime`, which is 0 on Shaheen III
(`scontrol show config`). The generator sets no `--wait`, so a reader can
finish its last steps; on another site, check `WaitTime` and that
`SLURM_WAIT` is unset. A stuck
shutdown is bounded by `teardown_timeout_s` (#75) instead. It keeps
`--kill-on-bad-exit=1`, which acts only when a program exits non-zero: if
the reader crashes, the simulation would otherwise block on its next SST
step until the time limit. In #72 step 1 it ended jobs whose readers
crashed in about 1.5 minutes. The two-step launch does the same for its
steps.

**Lustre.**
* One write larger than 2 GiB fails (`MAX_RW_COUNT`); an ADIOS2 aggregator
  with a 17 GB payload deadlocked or crashed. Keep the payload per
  aggregator under 2 GiB, or use one aggregator per node.
* Thousands of tasks creating files at once (`EveryoneWrites`) lock up the
  metadata server. BP5's default aggregation (`TwoLevelShm`, one aggregator
  per node) avoids that. `MaxOpenFilesAtOnce` does not help here: ADIOS2
  documents it as a reader-side limit on how many subfiles one process
  keeps open, for datasets with more subfiles than `ulimit -n` allows.
* Many small files: keep the stripe count low (`lfs setstripe -c 1`). The
  generator stripes each run's `data/` across all OSTs (`-c -1`) because
  BP5 aggregation writes a few large files.

**BP5 aggregation and shared memory.** BP5 coordinates writers through
`/dev/shm`. Several aggregators on one node each take their buffer (4 GB by
default), exhaust the node's memory, and get killed mid-write, leaving
truncated (about 3 MB) files. Use exactly one aggregator per node
(`NumAggregators` = staging nodes; that is also BP5's default), as the
generator's `AnalysisOutput` IO does. Leave `MaxShmSize` at its default:
ADIOS2 documents it as needing at least twice the largest per-process write
and says there is no point in more than 4 GB.

**Headless Catalyst.** On compute nodes without a display, Catalyst must
render through OSMesa (`VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow`,
see the top of this file). ParaView's `lib` directory must also be on
`LD_LIBRARY_PATH`: OSPRay loads its modules (Embree, OpenVKL) from there at
run time. Without it every reader rank segfaults in OpenGL setup
(`glad_gl_get_extensions`) before the first image (#72 step 1). The
generator's jobs set both.

**Catalyst renders with OSPRay.** The Paper 2 Catalyst slice and isosurface
templates use OSPRay, the CPU ray tracer (the volume template does not: see
"Catalyst volume images"): it is faster than
OSMesa's software rasteriser and is the like-for-like comparison with
Ascent's VTK-m ray tracer. Paper 1's template is unchanged. Measured at
64 + 4 nodes with the fixes below (two runs each): slices 1.60 s per step
with OSPRay against 2.45 and 2.60 s with llvmpipe on 24 threads; the
isosurface 43.5 s against 50.7 and 51.5 s.

## Catalyst reader performance

The in transit Catalyst reader rendered 5 to 13 times slower than Ascent's
(`Vis_Time` 13.7 s per step against 1.1 s at 64 + 4 nodes, 28 s against
4.3 s at 256 + 16). Two settings in the generated jobs did it; neither is
in ParaView or the reader.

* **The reader ran on one core.** The reader's `srun` set
  `OMP_PLACES=cores OMP_PROC_BIND=close`. The OpenMP runtime binds the
  process's main thread to its first place, one core, at start-up, and
  every thread that OpenMP does not create inherits that mask: OSPRay's and
  VTK's TBB pools and llvmpipe's threads. A probe of a running reader showed
  each rank's `Cpus_allowed_list` as a single core (`0`, `24`, `48`, ...),
  and the old runs used about 16 CPU seconds in a 17 s step. Ascent's VTK-m
  threads are OpenMP threads, each bound to its own core, so Ascent was not
  affected.
* **Mesa's reference rasteriser.** The job exported `GALLIUM_DRIVER=softpipe`
  and `LP_NUM_THREADS=1`. OpenGL still draws around OSPRay (the image blit,
  IceT's buffers, the scalar bar, the orientation axes), and softpipe took
  about 6 s of each 2048 x 2048 frame. llvmpipe is Mesa's JIT rasteriser.
* `OSPRAY_THREADS` does nothing: OSPRay 2.7 reads `OSPRAY_NUM_THREADS`. Once
  unbound, its TBB pool uses the rank's 24 cores without it (setting
  `OSPRAY_NUM_THREADS=24` changed nothing), so the generator no longer sets
  either.

The generator now gives the Catalyst reader `OMP_PROC_BIND=false
LP_NUM_THREADS=24` and the job `GALLIUM_DRIVER=llvmpipe`. The Ascent reader
keeps its binding: unbound, Ascent's slice step took 1.45 and 1.53 s
against 1.07 and 1.15 s. Paper 1 jobs keep the settings they were run with.

Slices, mean seconds per step over steps 1 and up (two runs per arm,
submitted together in shuffled order; the ADIOS2 2.13.0-rc1 build of PR
#103, so Ascent has its in-place mesh):

| Nodes | Catalyst before: `Vis_Time` / total | Catalyst after | Ascent |
| :--- | :--- | :--- | :--- |
| 64 + 4 | 13.94, 13.91 / 17.34, 17.11 | 1.59, 1.62 / 4.92, 4.95 | 1.07, 1.15 / 5.15, 5.03 |
| 256 + 16 | 27.34, 27.38 / 34.07, 34.05 | 4.29, 4.53 / 10.85, 11.19 | 4.95, 5.04 / 12.45, 12.53 |
| 512 + 32 | 24.95, 25.11 / 27.82, 27.99 | 3.88, 4.39 / 6.85, 7.36 | 5.17, 4.71 / 8.98, 8.56 |
| 1024 + 64 | 23.73 / 25.23 (10 Nov, one run) | 4.14, 4.69 / 5.65, 6.22 | 4.95, 5.28 / 6.50, 6.85 |

Volume `Vis_Time`: at 64 + 4, Catalyst 6.61 and 7.27 s before, 1.51 and
1.28 s after, Ascent 1.05 and 1.04 s; at 512 + 32, Catalyst 6.78 and 6.79 s
before, 0.48 and 0.63 s after, Ascent 0.54 and 1.08 s. The 1024 + 64
"before" in the slice table is the 10 November run of an older build, not
part of the A/B (the queue was shared, so that arm was dropped).

**Renders.** Unbinding changes no pixel. llvmpipe instead of softpipe
changes 68,000 to 86,000 of the 4.2 million pixels of a slice frame, almost
all by one level (OSPRay's image as Mesa blits it); the 236 pixels that
change by more than 32 levels are the orientation axes' lines and the
scalar bar's labels, the same 236 at 64 + 4, 256 + 16 and 512 + 32. A
volume frame changes in 674 pixels, all on those overlays (those volume
frames drew no volume; see "Catalyst volume images"). Each arm's frames
were identical from run to run. The same 4096^3 data rendered on different
reader counts differs only at slab seams: 102 to 108 pixels between 256 + 16
and 512 + 32, before and after alike, and 44 to 48 between 512 + 32 and
1024 + 64 after.

**The isosurface** was slow for other reasons: at 64 + 4 nodes after the
fixes above, 44 s per step, against 6.2 s for Ascent. The stage timers
showed Contour 21.7 s, GhostCells 8.4 s and OSPRay 11 to 13 s on rank 0.

* ParaView 6.0's Contour runs serial synchronized templates on image data.
  Its `FastMode` property should switch to flying edges, which is
  multithreaded, but `vtkPVContourFilter::ContourUsingSuperclass` copies
  every setting to the filter it runs except that one, so setting it changes
  nothing (43.4 and 43.7 s). The template now uses the `FlyingEdges3D` filter
  from ParaView's `AcceleratedAlgorithms` plugin, with Contour's normals and
  scalars. It is also the algorithm VTK-m's contour (Ascent) uses. About 2%
  of pixels change, by 1 to 3 levels and at most 78, as isolated pixels over
  the surface: flying edges triangulates ambiguous cells differently and
  keeps degenerate triangles. ParaView issue
  [#23459](https://gitlab.kitware.com/paraview/paraview/-/work_items/23459)
  reports the `FastMode` bug. The script loads the plugin by its path in the
  install the job's `CATALYST_LIB_DIR` points at, found at run time for the
  running ParaView's version: with ParaView 6.2.1, both the Shaheen
  module and our own GCC 13 superbuild, Catalyst does not find the install's
  plugin list, so loading it by name stops the run with "Plugin
  'AcceleratedAlgorithms' not found" (6.0 found it). `PV_PLUGIN_CONFIG_FILE`
  would also fix that, but ParaView force-loads every plugin in that list on
  every rank.
* GhostCells copies every array it is given, and `u` is not drawn. The
  template now passes only `v` and the ghost flags: bit-identical frames,
  44 to 38 s. With both `u` and flying edges' working arrays, a 64 + 4 run
  ran out of memory; with `v` alone it fits.
* Together: 19.5 and 20.4 s per step at 64 + 4 (filters 7.9 s, OSPRay
  11 to 12 s). OSPRay's share is the dense surface (v = 0.1 lies in the
  noise, so it has tens of millions of small triangles): VTK hands OSPRay a
  copy of the mesh every frame and Embree rebuilds its BVH. OpenGL was
  slower still (above).
* At 512 + 32 nodes (4096^3) the Catalyst isosurface runs out of memory on
  the readers at the first output, with flying edges and with Contour alike
  (two runs and one run; the reader component's sampled peak was 27.5 GB
  per rank, 8 ranks on a 384 GB node). Each rank holds as many points as at
  64 + 4, so the surface itself is the difference. Ascent's isosurface there
  takes 8.0 s per step. Fewer readers per node would fit it; that changes
  the fan-in, so it is not done here.
* With the job's old settings the 64 + 4 Catalyst isosurface also ran out
  of memory, in both runs.

**Reader allocations.** The ascent-perf work (#110) found every backend
reallocating its field buffers each step and the job's
`MALLOC_MMAP_THRESHOLD_` sending large VTK allocations to `mmap`.

* The Catalyst reader now keeps `u`, `v` and its point ghost flags across
  steps (members of `CatalystBackend`; `ReadRepartition` resizes a buffer
  only when its size changes), and refills the flags only when the piece's
  shape changes. The flags were a serial pass over every point each step;
  the `Mesh_Build` timer now reads 0.47 s on the first step and about 70 us
  after. Total seconds per step, two runs each, with the settings above:
  slices at 64 + 4 4.61 and 4.83 to 3.47 and 3.49 (`Blueprint_Time` 3.03 and
  3.23 to 2.10 and 2.11; system CPU 2.9 to 1.0 s per step), at 256 + 16
  10.72 and 10.77 to 8.81 and 8.74, at 512 + 32 6.76 and 7.32 to 6.22 and
  6.35; the isosurface at 64 + 4 23.33 and 24.93 to 23.09 and 22.80
  (`Blueprint_Time` 3.85 to 2.47). Frames are bit-identical before and after
  at all four, and still change from step to step. Peak reader memory rises
  by 0.3 to 1.0 GB, since the buffers now stay allocated between steps.
* `MALLOC_MMAP_MAX_=0 MALLOC_TRIM_THRESHOLD_=137438953472` on the reader
  (two runs each at 64 + 4, frames bit-identical) cut the slice step from
  4.95 and 4.69 s to 3.77 and 3.76 s, and the isosurface from 24.05 and
  23.74 s to 21.23 and 19.37 s, with peak reader memory on the isosurface up
  from 27.7 to 30.5 GB. #110 adds it to the reader's environment for both
  backends.

**Stage timers.** `Vis_Time` covers all of `catalyst_execute`. Each Paper 2
Catalyst script now writes ParaView's own scoped log to
`catalyst_timers/rank_<r>.log` when `GS_CATALYST_TIMERS=1`, and the reader's
`srun` turns on the `PARAVIEW_LOG_CATALYST_VERBOSITY`,
`PARAVIEW_LOG_PIPELINE_VERBOSITY` and `PARAVIEW_LOG_RENDERING_VERBOSITY`
categories (rank 0 also prints them to stderr). The reduction job runs
`catalyst_timers.py` and writes `<results>/<id>_catalyst.csv`: per step, the
mean and maximum over ranks of `execute` (`Vis_Time`), `overhead` (the
Blueprint check and Catalyst's bookkeeping, about 1 ms; the zero-copy
conversion to VTK runs inside `update`), `update` (the filters), `render`,
`icet_pass`, `icet_render` (the local OSPRay render), `icet_composite`,
`capture`, `png_write` and, with the v2 block sort patch, `block_sort` (all
`vtkBlockSortHelper::Sort` calls: the rank ordering for ordered compositing,
inside `icet_pass`, and any multi-block volume mapper's block sort). At 256 + 16 nodes the slice step after the fix
is filters 1.6 to 1.8 s, IceT's composite about 2.5 s (128 ranks at
2048 x 2048) and the PNG 0.24 s.

**A failing Catalyst script stops the run.** ParaView returns an error
status from `catalyst_execute` when the script fails to import or raises in
a step (102, "pipeline failed to initialize" or "failed to execute"), and
skips that pipeline on every later step. The reader and the simulation used
to ignore the status, so a broken script logged a near-zero `Vis_Time` (or
`execute` time) for steps that drew nothing, and looked like a very fast
run. Both now stop at once: every rank prints the step and status and calls
`MPI_Abort` where the error is seen, before any teardown (an SST close could
wait for its peers), and `--kill-on-bad-exit` ends the other program of an
in transit job. The Python traceback is above the error in the job's
stderr. A failed run keeps no per-step timings: they are written at the end
of the run.

## Catalyst node-local staging

The first Catalyst step of an in transit reader costs far more than the
steps after it, and most of that is start-up: Python starts in the first
`catalyst_execute`, and importing `paraview.simple` and VTK's extension
modules pages hundreds of shared libraries in from Lustre. At 64 + 4 nodes
the slices' step 0 took 21.4 s, of which 11 s were imports (13.2k major page
faults on one reader rank); `strace` shows only 1.5 s in file system calls,
because the page-ins of `mmap`ed libraries are not system calls. Node page
cache left by an earlier job did not predict a fast or slow run; within one
job, a second run on the same nodes does start fast ("Staging inline runs").

`generate_experiments.py --catalyst-stage` copies ParaView's `lib/` to
`/tmp/gs-catalyst-<job ID>` (local disk on Shaheen compute nodes, not tmpfs)
on the reader nodes alone, before `PHASE run_start`, and removes it after
the run (after a killed job, the site's Slurm epilog empties `/tmp`). The directory is created with mode 700 and must not exist yet;
each node checks its copy of the tarball against the recorded sha256 before
unpacking it, and checks that Catalyst's libraries are there after. The copy
is timed as `PHASE stage_start` / `stage_end` in the job output, apart from
the run, and `<results>/<id>_stage.txt` records the times, the tarball and
what the reader resolves from the copy (`ldd` on a reader node; the
telemetry's `ldd.txt` shows the job-wide environment). The reader then loads Catalyst from the copy:
`CATALYST_IMPLEMENTATION_PREFER_ENV=1` with `CATALYST_IMPLEMENTATION_PATHS`
(ahead of the `catalyst_lib_path` the reader passes to `catalyst_initialize`),
`CATALYST_LIB_DIR` for the plugins (#126) and the copy first on
`LD_LIBRARY_PATH`. `catalyst_lib_path` in the run's settings stays the
Lustre install, which names the build; `catalyst_stage` beside it records
the method, the directory, the tarball and its sha256, and the generator
refuses to put staged and unstaged runs of one configuration in one results
directory (`corpus_index.py` summarises them apart). In
transit, only Catalyst readers launched as one MPMD `srun` are staged: the
two-step launch does not fix which nodes the reader gets. Inline Catalyst
runs are staged with `--catalyst-stage-inline` ("Staging inline runs" below).

A staged job names each program's nodes: the job's first nodes for the
simulation and its last for the readers, given as `--nodelist` to both parts
of the MPMD `srun` and to every staging step (`<id>_stage.txt` lists the
reader nodes). Without the names, Slurm does not put the second program on
the job's last nodes. In job 16139690 (64 + 4) the copy went to
nid02813-02816 and the readers ran on nid02811-02812 and nid02815-02816;
the 16 readers without a copy loaded ParaView from Lustre, and the
isosurface failed with `Plugin 'AcceleratedAlgorithms' not found`, since the
plugin path it takes from `CATALYST_LIB_DIR` did not exist on their nodes.
With the names, a 4 + 2 test ran the readers on the staged nodes and wrote
its images.

Three things are needed besides the option:

- **The tarball**, once per ParaView install:
  `sites/shaheen/build-catalyst-stage.sh <install>` writes
  `<build dir>-lib.tar` and `.sha256` beside the build directory (for the
  6.2.1 superbuild, `software/paraview-6.2.1-gcc13-build-lib.tar`, 0.9 GB:
  `lib/` without `.debug` and static archives). The superbuild's LLVM,
  OpenVKL, OSPRay modules, Embree, Mesa and `libcatalyst` name the install's
  `lib/` by its absolute path in their own `DT_RPATH`, which the loader
  searches before `LD_LIBRARY_PATH`, so the script rewrites those paths in
  the packed copy to `$ORIGIN`-relative ones (622 libraries). Without that,
  46 libraries of the staged reader still came from Lustre. The generator
  checks the tarball against its `.sha256` before recording it.
- **A reader linked with `DT_RUNPATH`:** add `-DGS_READER_RUNPATH=ON` to the
  build's CMake options (`config.bash` leaves it off). The reader is linked
  with `--disable-new-dtags` by default, and its `DT_RPATH`, which names the
  Lustre install, beats `LD_LIBRARY_PATH`. With `RUNPATH` the job-wide
  `LD_LIBRARY_PATH` (ParaView's `lib/` first) also decides between libraries
  that ParaView and Ascent both ship: in practice `libz.so.1`, which then
  comes from ParaView's zlib 1.3.1 instead of Ascent's (also 1.3.1). Ascent's
  own libraries carry their own `RPATH`. Ascent slices from the two builds
  differed by at most one pixel in one frame (channel difference 1 or 2),
  as much as two runs of one build differ.
- **#126** for the isosurface: its script loads the AcceleratedAlgorithms
  plugin by path from `CATALYST_LIB_DIR`. By name, ParaView finds the plugin
  only from the install it was built in, and a staged isosurface fails in
  its first step; without #126 the generator refuses to stage it.
- The generator refuses `--catalyst-stage` for a reader without
  `DT_RUNPATH` (`readelf -d` on `--bin-path`'s `analysis-reader`).

The methods: `tar` has each reader node read the tarball from Lustre,
`sbcast` copies it to a placeholder step on the reader nodes (so the other
nodes get nothing) and each node unpacks it, `auto` picks `sbcast` from
`CATALYST_STAGE_SBCAST_MIN_NODES` (128) reader nodes. That threshold is an
estimate: at 32 reader nodes `tar` took 1.2 to 3.9 s and `sbcast` 8.3 to
8.8 s, and `sbcast` has not been timed above 32 (`tar` has, for inline runs,
below). Those times are from before each
node checked the tarball's sha256 and the job recorded `ldd`; with both, at
4 reader nodes, `tar` took 4.5 s and `sbcast` 10.1 s, and the frames stayed
identical.

Results at 512 + 32 nodes (22 Nov 2026, the RUNPATH build with #126, two
runs per arm, interleaved; first update is the range over reader ranks of
the time from `catalyst_initialize` to the first pipeline update):

| Pipeline | Arm | Copy (s) | Step 0 (s) | First update (s) | Steps 1+ (s) |
| :--- | :--- | ---: | ---: | ---: | ---: |
| slices | Lustre | | 26.4, 23.4 | 26.8 to 30.4 | 0.88, 0.89 |
| slices | staged | 3.9 (tar), 8.8 (sbcast) | 2.8, 2.9 | 5.0 to 5.4 | 0.89, 0.88 |
| isosurface | Lustre | | 44.7, 51.7 | 29.8 to 39.2 | 16.22, 16.78 |
| isosurface | staged | 1.2 (tar), 8.3 (sbcast) | 22.1, 23.7 | 5.0 to 6.4 | 16.38, 16.44 |

Every frame of every run was byte-identical within each pipeline, staged or
not. A probe of one reader's `/proc/<pid>/maps` found 362 or 363 files of the
6.2.1 install mapped from Lustre in each Lustre run and none in each staged run
(all from `/tmp`). Staging takes 20 to 30 s off the first step, the steady
state is unchanged, and the isosurface's first step still costs 6 to 7 s
more than its later ones. At 64 + 4 nodes the slices' step 0 went from 21.4 s
to 6.5 to 7.8 s with an earlier, partial stage (46 libraries still from
Lustre); the fully staged isosurface's step 0 was 20.3 to 20.5 s.

### Staging inline runs

`--catalyst-stage-inline`, given with `--catalyst-stage`, also stages the
inline Catalyst runs: the copy goes to all of the run's nodes, and the
simulation loads ParaView from it. Build `gray-scott` with
`-DGS_SIM_RUNPATH=ON` (the generator checks); `GS_READER_RUNPATH` does the
same for the reader. Both are off by default.

An inline run pays the start-up on every rank: ParaView is loaded in
`create_writer` and in the first output. Measured on 28 Dec 2026 with jobs
this generator wrote (`--catalyst-stage tar --catalyst-stage-inline
--fixed-addresses` against neither; set-up plus first output, one run each):

| Run | ParaView on Lustre (s) | Staged (s) | Copy (s) |
| :--- | ---: | ---: | ---: |
| 8 nodes, 1024^3, slices | 43.7 | 3.0 | 4.4 |
| 8 nodes, 1024^3, isosurface | 43.9 | 3.3 | 4.4 |
| 256 nodes, 4096^3, slices | 62.0 | 3.7 | 7.0 |

* The copy time includes the sha256 check of the tarball on every node.
* The images of each pair were byte-identical.
* Hand-written test jobs on nodes that had not loaded ParaView before gave
  49.3 to 64.7 s from Lustre (5 runs) and 2.7 to 2.9 s staged (2 runs) at 8
  nodes, and 61.8 s and 3.1 s at 256 nodes.
* `tar` is the method measured here. `sbcast`, which `auto` picks from 128
  nodes, has run inline once, at 8 nodes: the copy took 10.4 s and the images
  were identical. Give `--catalyst-stage tar` for large inline runs until
  `sbcast` has been timed at that size.
* A start-up time is comparable only between runs on nodes in the same state:
  a second run on the same nodes found the files in memory and started in 3.5
  to 4.6 s from Lustre too at 8 nodes. At 256 nodes it still took 27 to 30 s
  (3 runs).
* With `DT_RPATH` instead of `DT_RUNPATH`, 92 ParaView files still came from
  Lustre and the start-up was 10.6 to 13.9 s.
* The first few outputs after the start are slower in a staged run: at 256
  nodes the second and third took 0.72 to 0.73 s against 0.68 to 0.69 s with
  the same program loading ParaView from Lustre. From the seventh on there is
  no clear difference: 0.648 to 0.663 s against 0.647 to 0.651 s (21 outputs
  a run, 3 staged runs and 4 from Lustre). Runs with 2 or 3 outputs measure
  the slower ones.
* The `RUNPATH` build itself costs about 2% per later output (0.613 s against
  0.602 s at 8 nodes, 3 runs or more each), staged or not. The one library
  that differs is `libz`, which compresses the PNG and then comes from
  ParaView's build instead of Ascent's: the likely cause, not a proven one.
  Compare runs of one build.
* Not measured above 256 nodes.

## One slow rank

In 49 of the 253 valid Paper 2 runs checked on 28 Dec 2026, a normal step
took over 1.4 times the fastest at that size. In the 27 of them traced (up to
1024 nodes) one or two ranks computed the stencil 2 to 2.6 times slower than
the rest (4.2 times in one run), usually for the whole run, and every other
rank waited for them. It was a different node nearly every time, and more
ranks mean more chances: none at 64 nodes or fewer, 17 of 36 at 2048.

The cause found on one node is the address space randomization of Linux.
It puts each process's stack at a random address, and the stencil reads a few
values on the stack, in the `GrayScott` object and in the program's constants
for every cell. At some addresses two of them collide in the L1 cache's way
predictor, which on AMD's Zen cores uses a hash of the address, and they keep
evicting each other:

* The stencil with its stack at 9 million random addresses was slow at some
  of them every time (up to 5 times), and normal again with the stack one
  4 KB page away. One group of slow addresses fits the published hash
  (bits 12^27, 13^26, 14^25, 16^21, 17^22, 18^23).
* In 1.5 million starts without randomization, the only lasting slow ones
  were 12 on a single core, which looks like a disturbance on that core.
* A slow rank caught in a 256-node run had a normal clock and the
  instruction count of its other launches, but more than twice their L1
  misses, and its core was fine in the seven other launches. The addresses
  of a slow rank in a full run have not been recorded, so for the sweep's
  runs the cause is inferred from these signs.

`generate_experiments.py --fixed-addresses` starts both programs with
`setarch x86_64 -R`, which turns the randomization off for them alone. The
run's settings record `fixed_addresses`, and the generator refuses to put
repeats of one configuration with and without it in one results directory.
Off by default; Paper 1 jobs and the initialisations never get it.

It removes the lottery between ranks, not every unlucky layout. The stack
still moves with the size of the environment and the arguments, which differ
between configurations, and the 1.5 million starts had practically one
layout. All ranks of a run then share nearly one layout, so an unlucky one
would slow every rank, in every repeat of that configuration, and look like
a cost of its backend. The risk is small: of the 9 million stack addresses,
1 in 1,200 slowed the stencil by a quarter or more and 1 in 21,000 by 60% or
more. These rates are from a test program and do not predict how many slow
ranks a full run has: 1 in 21,000 would be about six among the 131,072 ranks
of a 2048-node run, and the 16 such runs scanned on 29 Dec 2026 had none to
two that slow. Check for an unlucky layout by comparing the median stencil time of a
configuration with the baseline at the same size.

To find a slow rank in a run, compare the ranks' `t.stencil` in
`perf/*/steps/*.jsonl` (packed into `perf.tar.gz` once the run is reduced):
halo and total step times are high on every rank, because all of them wait.

## Inline Catalyst hang

In the first Paper 2 sweep (22 to 23 Nov 2026), 20 of 21 inline Catalyst
render, volume and isosurface runs stopped in their first render and slept
until the 2 h limit, from 8 to 3072 nodes. The one that ended (64 nodes)
wrote 0-byte images. Inline `catalyst_io` runs, with no rendering, were
fine. Node telemetry showed every rank go idle about a minute into the run,
and a probe of the stuck ranks found their main threads waiting on Lustre
locks (`ldlm_completion_ast`, in a page fault, not a system call) next to
Mesa's shader cache thread (`disk$0`).

llvmpipe, which the Paper 2 jobs use (Paper 1 keeps softpipe), caches its
compiled shaders in `~/.cache/mesa_shader_cache`. In a Shaheen job `~` is
`/scratch/$USER`, so the cache is on Lustre, and every rank on every node
maps its index file to write it. The jobs that hung all wrote to it (its
directories and index carry the sweep's times). At 8 nodes (512 ranks), the
same job:

| Mesa shader cache | Runs | Result |
|---|---|---|
| Default, already holding the job's shaders | 2 | ended in 104 s |
| New, empty directory (`MESA_SHADER_CACHE_DIR`) | 3 | all hung |
| Off (`MESA_SHADER_CACHE_DISABLE=true`) | 5 | ended in 33 to 80 s |

The cache-off runs covered the render, volume and isosurface scripts,
once with ParaView's libraries staged to node-local `/tmp`. The cache only
spares a later process the compile; each rank keeps its shaders in memory
for the run either way. `generate_experiments.py` therefore exports
`MESA_SHADER_CACHE_DISABLE=true` in every Paper 2 job, inline and in
transit. Paper 1 jobs are unchanged: softpipe compiles nothing.

## Catalyst volume images

Every Catalyst volume frame from the Paper 2 template, inline and in
transit, showed only the background, the orientation axes and the scalar
bar: the same 40374-byte PNG at every step of every run. ParaView 6.2 does
not volume-render, with OSPRay, the partitioned image data Catalyst hands the
script (one image block per rank), and its volume representation has no
OSPRay mode (`VolumeRenderingMode` offers Smart, Ray Cast Only and GPU
Based). The same script with ray tracing off draws the volume. Merging the
blocks into one dataset ran out of memory at 1024^3 on one node, and
resampling to one image would break the template's like-for-like match with
Ascent (same data, no resampling).

The volume template therefore renders with VTK's volume ray caster
(`EnableRayTracing=0`), on the CPU through Mesa's llvmpipe; the slice and
isosurface templates keep OSPRay. At 1024^3 (the 8-node checkpoint, step
65000), against a serial `pvbatch` reference that resamples the same data to
one image and renders it with OSPRay:

| Image | Mean difference | Pixels > 32 levels apart (of 4.2 M) |
|---|---|---|
| Inline, 8 nodes, against in transit, 8 + 2 | 0.65 | 0 |
| Inline, 8 nodes, against inline, 1 node | 0.37 | 0 (none > 8) |
| Inline, 8 nodes, against the OSPRay reference | 5.3 | 133,213 |
| In transit, 8 + 2, against the OSPRay reference | 5.5 | 137,992 |

The Catalyst frames agree with each other at any rank count. The reference
differs evenly, by about 5 levels inside the cube, and more at its silhouette,
where VTK's ray caster accumulates less opacity over the short paths near
the edges. A serial `pvbatch` render of the 64 blocks with VTK's mapper is
not a reference: it ran out of texture units and dropped blocks.

**Timings of the earlier volume runs measure no volume.** The old template,
rerun at 8 + 2, wrote the same blank frame at all 6 steps, with 0.030 s of
IceT render time and 0.21 s of Catalyst execute time per step. The fixed
template took 1.02 s and 1.65 s. Catalyst volume times from runs made before
this change are the cost of drawing an empty frame, the axes and the scalar
bar, and writing the PNG, not of volume rendering, and need rerunning.

## Reader overwrite (`--transit-data-overwrite`)

The 8192^3 in transit hero data runs write 25 TB or more each, more than
`/scratch` holds. `generate_experiments.py --transit-data-overwrite` (off by
default) sets `overwrite_last_step` in the reader's settings for in transit
Catalyst (`catalyst_io`) and Ascent data runs, so the reader replaces its
last output instead of writing one per step (analysis/README.md). The
simulation's SST output and ADIOS2 data runs are unchanged.

A/B at 64 + 4 nodes (2048^3 checkpoint, 3 output steps, 24 Nov 2026), 3 runs
per mode, interleaved. Each cell is the median of the runs, with the
smallest and largest run in brackets; each run's value is its median over
output steps 1 and 2 (step 0 writes no existing file in either mode).

| Catalyst data | No overwrite | Overwrite | Change |
|---|---|---|---|
| Reader write (`Vis_Time`), steps 1+ | 6.15 s [6.01, 6.29] | 10.04 s [9.77, 10.06] | +63% |
| Reader write, step 0 | 5.82 s [5.71, 5.98] | 5.81 s [5.77, 5.86] | 0% |
| Reader `ADIOS_Wait`, steps 1+ | 0.19 s [0.17, 0.25] | 0.005 s [0.005, 0.006] | -97% |
| Reader step (`total_step`), steps 1+ | 8.31 s [8.17, 8.49] | 12.07 s [11.78, 12.22] | +45% |
| Reader `Step_Latency`, steps 1+ | 11.06 s [11.00, 11.31] | 12.76 s [12.47, 12.79] | +15% |
| Simulation SST write, outputs 2+ | 4.69 s [4.69, 4.84] | 4.63 s [4.59, 4.73] | -1% |
| Simulation loop | 11.9 s [11.9, 12.3] | 11.8 s [11.8, 12.1] | -1% |
| Output written | 440 GB, 99 files | 147 GB, 33 files | |

| Ascent data | No overwrite | Overwrite | Change |
|---|---|---|---|
| Reader write (`Vis_Time`), steps 1+ | 97.2 s [96.7, 97.6] | 99.5 s [99.3, 100.4] | +2.4% |
| Reader write, step 0 | 98.1 s [97.8, 99.2] | 97.8 s [97.6, 99.5] | 0% |
| Reader `ADIOS_Wait`, steps 1+ | 0.006 s | 0.006 s | 0% |
| Reader step (`total_step`), steps 1+ | 99.4 s [98.7, 99.8] | 101.8 s [101.6, 102.7] | +2.4% |
| Reader `Step_Latency`, steps 1+ | 148.3 s [147.6, 149.4] | 149.6 s [149.4, 151.1] | +1% |
| Simulation SST write, outputs 2+ | 51.0 s [50.6, 51.5] | 50.8 s [50.6, 51.6] | 0% |
| Simulation loop | 104.6 s [103.9, 105.6] | 104.3 s [103.7, 105.7] | 0% |
| Output written | 337 GB, 99 files | 112 GB, 33 files | |

**Overwrite changes the reader's write.** Writing over the files of the
previous step costs Catalyst 3.9 s more per step (+63%) and Ascent 2.3 s
(+2.4%); the first write, with no file to replace, costs the same in both
modes, so the extra time is the replacement of existing Lustre files. The
Catalyst reader, now slower than the simulation, no longer waits for data
(`ADIOS_Wait` near zero). The simulation was unaffected here: with 3
outputs, SST's queue absorbed the slower reader. With more outputs, a
reader that falls behind would hold the simulation once the queue fills.

**The last step's data is the same in both modes.** Catalyst: the piece
files are the same size and differ in 3 bytes (the time value, 2 against
0); `u`, `v` and `vtkGhostType` are byte-identical. Ascent: all 23 datasets
of the sampled domains match except `state/cycle` (2 against 0); runs of
one mode differ only in HDF5 file metadata. Runs of one mode wrote
identical Catalyst files.

## Flash storage (the `bandwidth` pool)

Shaheen III's `/scratch` has a flash pool (`bandwidth`) beside the default
disk pool (`capacity`); a directory is put on it with `lfs setstripe --pool
bandwidth`. Each user may keep 1 TiB there. We tested whether it speeds up
the data runs' writes (24 Nov 2026): inline ADIOS2 data, weak scaling,
write time per output step (the median of each run's 3 output steps), 3
runs per pool, made one at a time.

| Simulation | Data per step | `capacity` (default) | `bandwidth` (flash) |
|---|---|---|---|
| 8 nodes, 1024^3 | 17 GB | 1.34, 1.44, 1.45 s | 1.74, 1.75, 1.76 s |
| 64 nodes, 2048^3 | 137 GB | 1.36, 1.38, 1.41 s | 1.77, 1.77, 1.83 s |

**Flash was about 25% slower** (0.35 s more per step), at both sizes, and
the groups do not overlap. The write time stays flat from 8 to 64 nodes on
both pools while the data per step grows 8 times, so neither pool's
bandwidth is the limit at these sizes: the time is per-node work in ADIOS2
and the Lustre client, and flash adds a fixed cost there. Larger runs could
not be tested: one 4096^3 step (1.1 TB) is more than the flash quota.

Reading the restart checkpoint from flash was not tested. That read is not
in the timed loop (2048^3 about 3 s, 4096^3 11 to 48 s, 8192^3 127 to 151 s
from the default pool), and only the 2048^3 checkpoint fits the quota.

So the sweep writes to the default pool only, and we did not ask KSL for
flash space.
