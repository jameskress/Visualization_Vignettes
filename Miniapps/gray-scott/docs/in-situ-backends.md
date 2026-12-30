# In situ backends

How the Gray-Scott miniapp hands its data to each backend, and the rules they
all follow so that their results and timings can be compared. It is the reference for phase 3 (#28):
the shared rules, each backend's adaptor, how to test them and how to
build against the workstation SDKs.

Performance records for every backend are described in the
[README's Performance section](../README.md#performance).

## At a glance

| Backend | What it receives | Zero-copy mechanism | Ghost metadata | Pointer lifetime |
| :--- | :--- | :--- | :--- | :--- |
| Ascent | shared Blueprint tree | `set_external` on u, v | `ascent_ghosts` (element, int32, 0 owned, 1 ghost) | the solver's arrays, valid between steps |
| Catalyst | shared Blueprint tree | `set_external` on u, v | `vtkGhostType` (element, uint8, `DUPLICATECELL` = 1) | the same; ParaView wraps them per `catalyst_execute` |
| Kombyne-lite | `kb_rgrid` | `KB_MEM_BORROW` | ghost-cell mask (0 ghost, 1 real); exported as `__ghostCells` | borrowed for the duration of `kb_simulation_execute` |
| PVTI | `vtkImageData` in a pipeline, owned cells only | none: u and v gathered into buffers allocated at start-up | none in the files (readers make their own) | borrowed for the duration of `Write()` |
| ADIOS2 | global L^3 arrays, owned points only | memory selection (span and default modes copy) | none needed (each point stored once); `gs_*` attributes | until `EndStep()`; checked after it |

The three in situ backends share the geometry (origin `(offset - 1) * 0.1`,
spacing 0.1, each rank's full ghosted block) and the ownership rule (a cell
belongs to the rank owning its low corner). That is what makes their
outputs comparable cell for cell. The two file formats are the exceptions
in form, because a file is read later on a decomposition of the reader's
choosing, and ghost flags in it would describe the writer's. PVTI writes
each rank's owned cells under the same ownership rule, with neighbouring
pieces sharing one point plane and no ghost arrays (#181). ADIOS2 writes
owned points only, as one global L^3 array with origin 0, and no cells or
ghosts. A reader that cuts it into blocks must add the overlap layer and
the periodic wrap itself before its cells match the others (ADIOS2
section).

## The shared mesh description

Every Conduit-based backend gets the same Mesh Blueprint tree, built by
`simulation/mesh_blueprint.h` (#20). Ascent and Catalyst (#21) publish it.
Kombyne-lite and PVTI take their own objects, so they use the same geometry
helpers and ownership instead (#23); PVTI writes only the owned cells
(PVTI section).

**Mesh.** One Blueprint domain per rank, with `state/domain_id` set to the
rank. A uniform coordset and topology cover the rank's whole ghosted array,
`size + 2` points per axis. Point `i` of the local array is global point
`offset + i - 1`.

**Coordinates.** The origin is `(offset - 1) * 0.1` and the spacing is
0.1. That is the spacing every shipped camera assumes; the solver itself
is dimensionless.

**Fields.**

* `u` and `v` are vertex fields attached with `set_external`, so the
  backend reads the solver's own arrays and nothing is copied. Building
  the tree does no per-point work: about 33 microseconds per step at 64^3.
  The ghost flags are computed once, at start-up.
* The tree is verified with `conduit::blueprint::mesh::verify` on the
  first write. Its shape never changes after that.

**Ownership.** A cell belongs to the rank that owns its low corner point.

* Cells whose low corner is in the low halo are ghosts; the neighbour
  below owns them.
* Cells whose low corner is the last owned point bridge to the
  neighbour above, and are owned here.

Every global cell, including the periodic wrap-around cells, is therefore
owned by exactly one rank. On 4 ranks at 64^3 that is 4 x 32 x 32 x 64 =
64^3 owned cells, with no gaps and no doubles at rank boundaries.

**Ghost fields.** Each backend gets the convention it reads, all computed
from the same ownership rule:

| Field | Association | Type | Values | Read by |
| :--- | :--- | :--- | :--- | :--- |
| `ascent_ghosts` | element | int32 | 0 owned, 1 ghost | Ascent strips cells outside [0, 0] before rendering (`ascent_main_runtime.cpp`) |
| `vtkGhostType` | element | uint8 | 0, or `DUPLICATECELL` = 1 | VTK and ParaView (`vtkDataSetAttributes.h`) |
| `vtkGhostType_points` | vertex | uint8 | 0, or `DUPLICATEPOINT` = 1 | offered to Catalyst (#21); a Blueprint tree cannot hold two fields named `vtkGhostType` |

**Halo freshness.** `iterate()` exchanges halos before it updates, so
afterwards the halo is one step behind the interior. Each output step
therefore calls `GrayScott::refresh_halos()` before the backend runs. The
call is the same for every backend and is timed under `halo`, and it does
not change the solution.

## Ascent

`simulation/writerAscent.cpp` publishes the shared tree with only the
`ascent_ghosts` field.

* The actions file named in `ascent_options.yaml` is read once, at
  start-up. It used to be read from disk on every step.
* With `overwrite_last_step`, relay extracts are replaced by a manual save
  that overwrites the previous one.

Timers (README, Performance):

| Timer | Measures |
| :--- | :--- |
| `wrap` | building the tree |
| `execute` | `ascent.publish` and `ascent.execute` |
| `io` | the manual relay save (zero otherwise) |

Ascent's own render and extract output happens inside `execute`. Its
per-filter timings (the `timings` option in `ascent_options.yaml`) give a
finer split; see the build and run guide.

The scripts are in `configs/ascent_scripts/`. Cameras assume the 0.1
spacing above, so the domain spans 0 to 6.4 for L = 64.

Checked on 1, 2 and 4 ranks (64^3, volume render of `v`):

* The mesh verifies on every rank.
* The data range in the rendered images is identical.
* No seams or gaps appear at rank boundaries.
* 0.4% of pixels differ by more than 8 of 255 between 1 and 4 ranks. This
  is volume-render sampling and compositing across domains. #24 adds an
  exact ghost-volume test.

## Catalyst (ParaView 6.2)

`simulation/writerCatalyst.cpp` puts the shared tree on the channel `grid`
with the `vtkGhostType` cell field (#21). ParaView's Conduit reader
recognises the name and makes it the cell ghost array.

* Each block sits at its true global position, over its full ghosted
  array.
* The old adaptor copied u and v without halos and shifted each block's
  origin until the pieces touched. Both are gone.
* Zero-copy, checked: the address of `u` that the adaptor logs on its
  first write equals the address of the `u` array in the vtkImageData that
  ParaView builds for that rank.

Timers:

| Timer | Measures |
| :--- | :--- |
| `wrap` | building the tree |
| `execute` | `catalyst_execute`: ParaView's conversion plus the pipeline or script, including any files it writes |
| `io` | not separated from `execute` |

Checked on 1, 2, 4 and 8 ranks at 64^3, step 100, with a test script that
integrates areas using ParaView's `IntegrateVariables` (which skips
`DUPLICATECELL` cells):

| Quantity | 1 rank | 2, 4 and 8 ranks |
| :--- | ---: | ---: |
| contour v = 0.2, area | 17.2025866257 | identical to 10 digits |
| slice at x = 3.25 (inside a cell layer), area | 40.96 | identical |
| slice at x = 3.2 (exactly on the 2-rank boundary plane), area | 40.96 | 81.92 |

The contour has no cracks and no doubled faces. The one case that doubles
is a cut lying exactly on a grid plane that two blocks share:

* Each rank cuts its own owned cell face on that plane, and ParaView's
  cutter output carries no ghost flags to drop one of the copies.
* Avoid exact grid planes at rank boundaries, or deduplicate afterwards.

The cell ghost count per rank equals the low-halo cells, for example 8353
of 139425 on a 33 x 65 x 65 cell block.

The shipped scripts in `configs/catalyst_scripts/` follow what the
renders on 1, 2, 4 and 8 ranks showed. Volumes are rendered straight from
the producer: a `GhostCells` filter under a volume cracks it at rank
boundaries. Surface filters (Clip, Contour) read `GhostCells(producer)`:
with ghosts on the low side only, the high face of each block is otherwise
drawn as an internal surface, and contour normals there are one-sided.
Colour maps are pinned so that every rank count gets the same colours.

Rendering needs no X display: the ParaView 6.2 source build renders
through EGL with `VTK_DEFAULT_OPENGL_WINDOW=vtkEGLRenderWindow` (pass it
to the ranks with `mpirun -x`).

## Catalyst in transit through AdiosCatalyst (#221)

With `"catalyst_implementation": "adios"` the Catalyst writer loads Kitware's
[AdiosCatalyst](https://gitlab.kitware.com/paraview/adioscatalyst) (tag
v0.2) instead of ParaView Catalyst. The simulation side is the same:
the same Blueprint tree, `vtkGhostType` included, and the same Catalyst
script. AdiosCatalyst writes each `catalyst_execute` to an ADIOS2 stream, and
its `AdiosReplay` program rebuilds the Conduit tree on its own ranks. It then
runs the script there through ParaView Catalyst. This is a second in transit
path beside the analysis reader (ADIOS2 section). It differs from the
analysis reader in two ways:

* It carries the simulation's blocks, not a global array. Each replay rank
  gets whole blocks, with no repartition: 8 simulation blocks on 3 replay ranks
  become 3 + 3 + 2. The images and ghost counts therefore match in situ
  Catalyst. The slices include the halo layer outside the global domain, as
  in situ slices do, and the analysis reader's do not.
* `info.cycle` in the script is the simulation step, as in situ. The
  analysis reader numbers its outputs 0, 1, 2, ...

Build it with `sites/build-adioscatalyst.sh`; the site READMEs have the
versions and settings (#224). v0.2 needs Catalyst 2.1 or newer, and a ParaView
6.2.1 superbuild ships Catalyst 2.0, so Catalyst 2.1 is a separate install.
Build the miniapp against it too (`catalyst_DIR`), so the simulation holds one
Catalyst.

Run it as two launches, because AdiosReplay opens its stream on its own
`MPI_COMM_WORLD`:

```bash
# settings: "output_type": "catalyst_insitu", "catalyst_implementation": "adios",
#           "catalyst_lib_path": "<adioscatalyst>/lib/catalyst",
#           "adios_config": "configs/adios2_configs/adioscatalyst.xml",
#           "output_file_name": "gs-stream"
mpiexec -n 4 build/gray-scott --settings-file=settings-catalyst-adios.json &
CATALYST_IMPLEMENTATION_PATHS=<paraview>/lib/catalyst \
  mpiexec -n 2 <adioscatalyst>/bin/AdiosReplay configs/adios2_configs/adioscatalyst.xml gs-stream
wait
```

`sites/run-adioscatalyst.sh` does this in a new run directory, and stops the
other program if one fails. For the clusters, `sites/shaheen/run-adioscatalyst.sbat`
and `sites/ibex/run-adioscatalyst.sbat` are ready job scripts: the simulation
runs on all nodes but the last, AdiosReplay on the last.

* Both programs read the same XML. AdiosCatalyst declares the IO `Writer` and
  AdiosReplay declares `Reader`; the shipped file uses SST, one step in flight, Block.
* The writer passes the simulation's communicator as `catalyst/mpi_comm`.
  AdiosCatalyst otherwise opens on `MPI_COMM_WORLD`, which with
  `--mpi-split-color` would hold other ranks.
* Extra replay ranks are idle: with more ranks than the simulation, some
  receive no block. In v0.1 those crashed (`FillNode`); v0.2 runs.
* AdiosReplay prints one "failed to open library ... libcatalyst-paraview.so"
  line per rank for AdiosCatalyst's own directory, then loads ParaView from
  `CATALYST_IMPLEMENTATION_PATHS`. It is harmless.
* Timers: `execute` is the conversion to ADIOS2 and the hand-off to the
  engine (SST `EndStep`, which waits while the replay is one step behind),
  not the pipeline. The pipeline's time is AdiosReplay's own, and it is
  not logged yet.
* The run metadata records `backend.catalyst_implementation`, and
  `backend.implementation_library`: the real path of the
  `libcatalyst-<implementation>.so` that was loaded. `backend.version` is
  only the Catalyst API and VTK, the same for every AdiosCatalyst build, and
  AdiosCatalyst has no version of its own, so the install path is what
  names the build. `sites/build-adioscatalyst.sh` writes the tag, commit and
  dependencies to `<install>/adioscatalyst-build.txt`. (A Kombyne API stub
  build records its `libkombyne.so` in `implementation_library`.)

Checked on the workstation (ParaView 6.2.1, ADIOS2 2.13 `release_213`
8d7270164, AdiosCatalyst v0.1): at 64^3, the ghost-aware counts and the
slice images at steps 0 to 100 match in situ Catalyst for 4 -> 2, 3 -> 1
and 3 -> 3 (simulation -> replay ranks). The images differ in at most 28 pixels, the same
compositing noise as in situ 1 vs 4 ranks. The ghost volume test runs it (`adioscatalyst` row below).
With v0.2 it passes on the workstation, and in one-node jobs on Shaheen and
Ibex (28 Dec 2026), with the same count and volume as in situ. The job scripts
also ran on both clusters with 8 simulation ranks on one node and 4 replay
ranks on another: both programs exited with 0 and all 10 images were written.

## Kombyne-lite (free version 1.5)

Kombyne takes its own grid objects, not a Conduit tree. Its adaptor
(`simulation/writerKombyne.cpp`, #23) builds a rectilinear grid
(`kb_rgrid`) over the full ghosted block:

* The axis coordinates come from `gs_mesh::axis_points` (the same origin
  and 0.1 spacing).
* `U` and `V` are passed with `KB_MEM_BORROW`, so there is no copy.
* The ghost-cell mask comes from the shared ownership rule, in Kombyne's
  convention: 0 = ghost, non-zero = real (`kombyne_data_ugrid.h`).
* The coordinates and mask are built once and borrowed every step.
* The old adaptor copied u and v without halos and built per-point
  coordinates, which left a one-cell gap between ranks.

Cost per output step, old adaptor (9f77464^, `kb_sgrid` of the interior,
float coordinates built every write, `KB_MEM_COPY` of `u_noghost()`) against
the current one, both built from the same tree. Workstation, 256^3, 8 ranks
of 4 OpenMP threads, 5 outputs, `write_step` slowest rank, median of 3 runs
(2026-11-15):

| Script | Old | Current |
| :--- | ---: | ---: |
| One slice of V, 1024 x 1024 PNG | 236 ms | 143 ms |
| `kombyne-save-data.yaml` (VTK export) | 126 ms | 46 ms |

The export is also smaller (1.4 GB against 2.2 GB for the five steps): the
current grid stores three axis arrays instead of a coordinate per point.

Timers: `wrap` (building the handles, about 50 microseconds at 64^3) and
`execute` (`kb_simulation_execute`, including its exports).

Checked by exporting with `kombyne-save-data.yaml` on 1, 2 and 4 ranks and
reading the files in ParaView:

* Contouring v = 0.2 over the cells with `__ghostCells` >= 1 gives the
  same area on every rank count.
* The owned volume is 262.144 (6.4^3) on every rank count.

Kombyne's VTK export writes the mask as `__ghostCells` in Kombyne's
convention, not as `vtkGhostType`, so ParaView does not treat it as a ghost
array. Contouring the exported files without the threshold double counts
the halo cells: area 17.61 on 2 ranks and 18.01 on 4, against 17.20.
Readers of Kombyne exports must apply the mask; #24's test does so.

## PVTI (VTK XML)

`simulation/writerPVTI.cpp` (#23, #181) writes the standard PVTI layout,
with the same spacing and ownership as the other backends:

* **Extents:** each piece holds the cells its rank owns, from `offset` to
  `offset + size` on each axis in global point indices. Its last point
  plane is the neighbour's first (taken from the halo), so neighbouring
  pieces share one point plane and no cell is in two pieces. The whole
  extent runs from 0 to L, the periodic wrap-around cells included.
* **Fields:** `u` and `v`, written as doubles. A piece is not contiguous
  in the solver's ghosted arrays, so each write gathers it into two
  buffers allocated at start-up (one copy, no allocation) and VTK borrows
  those (`SetArray(..., save = 1)`).
* **Ghosts:** none in the files. ParaView's parallel .pvti reader
  (pvbatch, pvserver) ignores the file's pieces and splits the whole
  extent across its own ranks, so ghost flags written for the writer's
  decomposition are wrong for the reader's. Readers make ghosts with
  `GhostCells` when a filter needs them, as in situ pipelines do.

Until #181 each piece was the full ghosted block (whole extent -1 to L),
with `vtkGhostType` on the low-halo cells and on the halo points. That read
correctly in serial and on 2 pvbatch ranks, but on 4 ranks the layer that
two pieces overlapped in, flagged as ghost in the higher piece only, landed
only on reader ranks where it was a ghost and was dropped: at L = 64 from 4
writers, 1.6% of the volume was missing and 5.3% of the volume-rendered
pixels changed. `tests/pvti_parallel_read` reads the files with pvbatch on
several rank counts and fails on that. Serial reads are unchanged: the
volume image of the new files is pixel-identical to the old.

Timers: `wrap` (building the image and gathering the piece inside the
pipeline, about 0.15 ms per rank at 64 x 64 x 32) and `io` (the rest of
`Write()`).

Checked in ParaView 6.2.1 (`tests/pvti_parallel_read`), 4 writers at
L = 64 and 8 writers at L = 37, read on 1, 2, 3, 4 and 8 pvbatch ranks:

* The volume is (L x 0.1)^3 (262.144 at L = 64) on every reader rank
  count, to 2e-12.
* The integral of v agrees to 1e-14 and the area of the contour v = 0.15
  to 1e-14 across reader rank counts.
* The volume and contour images match one reader (no pixel off by more
  than 24/255), and the contour image matches Catalyst in situ.

## ADIOS2 (BP5 files and SST staging)

`simulation/writerADIOS.cpp` (#22) writes `U` and `V` as global L^3
arrays.

**What is stored.** Each rank's block holds its owned points only, so every
global point is stored exactly once and no halo is written. There is
nothing for a reader to deduplicate. The geometry matches the shared
description: point i sits at i * 0.1 (the `Fides_Origin` and
`Fides_Spacing` attributes).

**Attributes for readers.**

| Attribute | Value |
| :--- | :--- |
| `gs_point_ownership` | "each global point stored once" |
| `gs_halo_layers_written` | 0 |
| `gs_periodic` | {1, 1, 1} |
| `gs_ghost_policy` | "readers add their own overlap layer and flag it ghost" |

A reader that builds one mesh per block, such as the in transit analysis
reader, must read one extra layer of points past the high side of its
block itself, wrapping around because the domain is periodic. Otherwise
there is a one-cell gap between blocks. Those added points are ghost
points (`DUPLICATEPOINT`), but the cells they close are owned by the
block: only cells whose low corner belongs to another block are ghosts.
Flagging every cell that touches an added point would remove owned
boundary cells and open the gap again. The analysis reader does this
between its own pieces only: the last piece along each axis adds no plane,
so the periodic wrap-around cells (between the last global point and the
first) are not built, and the reader's mesh covers (L-1)^3 cells, not L^3.
Its Catalyst backend flags the added points `DUPLICATEPOINT`, and its
Ascent backend marks every cell owned (`ascent_ghosts` = 0). Ascent has no
point ghost field, so in Ascent the added points are not flagged and a
point-based query counts them twice (#42).

**The three write modes.**

| Mode (setting) | Copies made by the miniapp | `wrap` | `execute` | `io` |
| :--- | :--- | :--- | :--- | :--- |
| default | one: `u_noghost()` into a local vector (ADIOS2 may copy again into its own buffer; that depends on the engine) | the copy | `BeginStep` and the `Put` calls | `EndStep` |
| `adios_span` | one, straight into ADIOS2's buffer | the copy | `BeginStep` and the `Put` calls | `EndStep` |
| `adios_memory_selection` | none: ADIOS2 reads the interior of the ghosted arrays | 0 | `BeginStep` and the `Put` calls | `EndStep` |

In every mode, `io` also includes the close and reopen that
`overwrite_last_step` does before each write. With `adios_endstep_barrier`
(a diagnostic, off by default) the ranks meet in an `MPI_Barrier` just
before `EndStep`, timed as `endstep_barrier` and kept out of `io`: the
barrier is the wait for the slowest rank, and `io` is what is left, the
engine's own time. Rank 0 also writes `gs_endstep_wall`, its wall-clock
time entering `EndStep`, which the in transit reader turns into
`Step_Latency` (analysis/README.md).

Span is checked with BP5 only; SST has no span `Put()`, so with SST the
writer logs a warning and uses the default mode. Memory selection works
with SST when SST marshals with BP5, its default: an in transit run with
memory selection on (L = 65, 8 writers, 3 to 8 readers, slab and brick)
read back bitwise identical to a BP5 file written without it. With
`MarshalMethod=FFS`, or with ADIOS2 older than 2.9.2 (whose SST BP5
marshalling ignored memory selections), the writer turns memory selection
off and says so. FFS
is not worth using here anyway: with ADIOS2 2.11 on a workstation it
returned wrong values even in the default mode (not investigated; nothing
in this repository sets it).

**Pointer lifetime.** `Put()` is deferred: ADIOS2 may read the memory at
`Put()` or at any point up to `EndStep()`, depending on the engine. Each
pointer handed to `Put()`, and the data it points to, must therefore stay
valid and unchanged until `EndStep()` returns:

* The solver's arrays in memory-selection mode. Nothing writes them
  during `write()`; the writer also checks after `EndStep()` that they
  have not moved, and aborts if they have.
* The local vectors in the default mode. They are const and live until
  the end of the block that contains `EndStep()`.
* ADIOS2's own span buffer in span mode, filled before `EndStep()`.

**Checked.** BP5 files on 1 and 4 ranks in all three modes: the stored
`U` at step 100 is identical at full precision across modes and rank
counts. That holds because the solver is bitwise identical across rank
counts (#15) and each point is stored once. The SST in transit path was
first checked once the reader linked; see Building against the workstation
SDKs for the run.

**Startup (#78).** The analysis reader waits `sst_open_timeout_s` seconds
(default 600) for the simulation's SST stream to appear. Before, it used
ADIOS2's default of 60 s: at 1024 nodes the simulation was still reading a
1.1 TB checkpoint when every reader rank gave up. The simulation prints
`restart read: N s (slowest rank)` and records `restart_read_s` in
`metadata.json`. Both programs now print a fatal error from every rank
that throws it; in an MPMD job world rank 0 is a simulation rank, so a
rank-0-only message used to hide every reader error.

**Overlap (#76).** The reader ends each SST step as soon as it has read
the step's fields, then renders or writes. With `QueueLimit` reached, the
simulation used to wait for the reader's whole render before it could hand
over the next step; now it waits only for the read. The `adios_writer`
backend writes the staged data back to BP5 from the staging nodes (see the
analysis reader's README).

**Shutdown (#75).** An in transit run can finish every step and write every
output, then never exit. On Shaheen III with ADIOS2 2.12, SST's RDMA data
plane sometimes hangs in writer teardown (libfabric `fi_close` spinning in
`fini_fabric`), and every other rank then waits in `MPI_Finalize`. No SST
parameter bounds this; `OpenTimeoutSecs` is SST's only timeout. So both
the simulation and the analysis reader:

* write their performance log before closing the output;
* allow `teardown_timeout_s` seconds (default 300) for the close and
  `MPI_Finalize`; after that each process prints `teardown did not finish
  within N s ...` to stderr and exits with status 0.

With a streaming output (SST) the simulation's close and `MPI_Finalize`
also wait, legitimately, for the reader to finish its last steps, which can
take longer than `teardown_timeout_s` (a slow file system under a Catalyst
data extract, say). The simulation used to count that wait, exit, and take
the still working reader down with it in an MPMD job: the reader died in
its next collective (`PMPI_Barrier: Other MPI error`) and the job failed
with every result written. So when the reader's `Run()` has finished on
every reader rank, reader rank 0 creates `<stream>.reader-done` next to the
stream, and the simulation's guard counts `teardown_timeout_s` only from
then on. It waits for the marker at most `teardown_reader_wait_s` seconds
in all (default 3600); while it waits, simulation rank 0 prints `the in
transit reader has not finished; waiting for it`. A reader that finishes
inside the first `teardown_timeout_s` still leaves teardown the full
`teardown_timeout_s` from then. If the wait runs out, the guard says `the
in transit reader has not finished after ... s` and exits, since the
reader's results may be incomplete. One simulation rank per node checks
the marker; it tells the node's other ranks through a flag file in
`/dev/shm`, so the file system sees one check per node every 10 s. The flag
is created only as a new file and accepted only as a regular file owned by
the job's user, so another user on a shared node cannot plant it; where
`/dev/shm` cannot be used, every rank checks the marker itself. The guard's
lines carry the wall-clock time.

Every result is on disk by then. The launcher may still call the end
abnormal, because the processes skipped `MPI_Finalize` (Open MPI's `mpirun`
returns 1; Slurm may mark the step failed): check the stderr line, the
images and `summary.json` rather than the job state. Set
`teardown_timeout_s` to 0 to wait forever. The simulation also honours
`GS_TEST_STUCK_TEARDOWN=1`, a test-only hook that makes the close never
return.

SST's MPI data plane (`DataTransport="MPI"`) shut down cleanly in the same
tests but crashed the simulation (`MpiReadRequestHandler`) with the
Catalyst reader at 64 + 4 nodes; the transport choice for large runs is
tracked in #72.

## Zero-copy and allocations (#25)

**Pointer checks.** Each adaptor checks that the array it hands the backend
is the solver's own (`Writer::check_zero_copy`). Debug builds check every
write; release builds check the first. A copy aborts the run.

| Adaptor | What is compared |
| :--- | :--- |
| Ascent and Catalyst | the data pointer of `fields/u/values` |
| PVTI | since #181, the pointer inside VTK's `u` array against the writer's own piece buffer: PVTI writes owned cells only, which are not contiguous in the solver's arrays, so it gathers them into buffers allocated at start-up by design, and VTK must borrow those |
| ADIOS2 memory selection | nothing to compare: `Put` takes the solver's own pointer directly, and the writer checks after `EndStep()` that the arrays have not moved |
| Kombyne | no getter exists; `KB_MEM_BORROW` is the API's zero-copy guarantee |

**Allocation counts.** Built with `-DGS_COUNT_ALLOCATIONS=ON -DENABLE_TIMERS=ON`, on 2 ranks
at 64^3 for 30 steps with output every 10:

| Backend | solver step, steps 1 to 30 | wrap, per write (allocations / bytes) | whole backend call, per write |
| :--- | ---: | ---: | ---: |
| none | 0 | 0 / 0 | 0 |
| PVTI (since #181, 6 Dec 2026) | 0 (1 inside Open MPI) | 53 / 7 KB (the gather itself allocates nothing) | about 1000 |
| Catalyst | 0 | 389 / 20 KB | 4701 |
| Kombyne-lite | 0 | 48 / 5 KB | 1775 |
| ADIOS2 default | 0 | 2 / 2 MB (the deliberate copy of u and v) | 338 |
| ADIOS2 span | 0 | 0 / 0 | 334 |
| ADIOS2 memory selection | 0 | 0 / 0 | 346 |

How to read it:

* **Solver step:** nothing in our code allocates. Open MPI allocates
  about 147 KB on the first exchange, and rarely grows a 4 KB buffer
  later; the PVTI run shows one such growth on one rank.
* **Wrap:** no backend allocates field-sized memory except the ADIOS2
  default mode, which is the copying mode by design. The remaining wrap
  allocations are metadata: Conduit tree nodes, VTK array objects and
  Kombyne handles, rebuilt each write.
* **Whole call:** the counts are the backends' own internal allocations.
  They are reported, not failed.

## Ghost volume test (#24)

`tests/ghost_volume/ghost_volume.py` checks the ghost handling of every
backend end to end. The README's Testing section shows how to run it.

At 64^3, step 100, cells with u <= 0.3 on every corner:

| Backend | Counted by | 1, 2, 4 and 8 ranks |
| :--- | :--- | :--- |
| ADIOS2 | `bpls`, counted on the periodic global array (the reference) | 356 cells, volume 0.356 |
| Catalyst | Threshold, then IntegrateVariables, in situ | 356 cells, volume 0.356000097 |
| AdiosCatalyst | the same script in AdiosReplay on 1, 1, 2 and 3 ranks (`GS_ADIOSCATALYST_DIR` set) | 356, 0.356000097 |
| PVTI | the same pipeline on the files, in pvpython | 356, 0.356000097 |
| Kombyne-lite | the same, after masking with `__ghostCells` | 356, 0.356000097 |
| Ascent | threshold pipeline and relay extract, owned cells counted with h5py | 2460 (any-corner rule) |

The volume differs between the reference and the other three. ParaView
integrates the threshold output, whose points are float32, so its volume
differs from 356 x 0.1^3 by 2.7e-7 relative. The comparison uses 1e-12
between backends integrated the same way and 1e-6 against the analytic
value.

Ascent's threshold keeps a cell if any corner is in range; this Ascent has
no all-corners option. Its count is therefore compared with the ADIOS2
reference under the same rule (2460 on both). Ascent's pipelines keep ghost
cells, and Ascent strips them only before rendering, so the extract still
carries `ascent_ghosts` and the test counts cells where it is 0. The
rendered images are checked separately (Rendering, below).

## Rendering

The images are the acceptance test: a seam, crack or internal face at a
rank boundary is a failure even when the counts above agree.
`tests/render/render_check.py` (CTest label `render`) renders each backend
on 1 and 4 ranks with the same camera and fixed colour ranges, and fails
if more than 0.1% of pixels differ by more than 24/255. The images stay in
the build tree under `tests/render/<backend>/` for review.

Workstation, 64^3, step 2000, 4 vs 1 ranks (pixels off by more than 24/255):

| Backend | Volume | Contour |
| :--- | :--- | :--- |
| Catalyst | 0.002% | 0.000% |
| Ascent | 0.000% | 0.000% |
| PVTI | 0.000% | 0.000% |
| Kombyne-lite | (no volume) | 0.012% |

The PVTI row reads the files in serial pvpython, which takes the writer's
pieces as written, so it cannot see a fault that appears only when a
parallel reader splits the extent differently. `tests/pvti_parallel_read`
(PVTI section) covers that case.

The pre-#21 adaptor, which moved each rank's block back by one cell per
block index instead of marking ghosts, fails the same check: 2.1% of
volume pixels and 15% of contour pixels change between 1 and 4 ranks. Its
images looked continuous, but each rank boundary lost one cell layer and
the structures moved as ranks were added.

Rules each backend needs for clean images:

* **ParaView / Catalyst.** Render volumes straight from the producer. Put
  a `GhostCells` filter before surface filters (Contour, Clip, Slice). The
  adaptor marks one ghost layer, on the low side of each block, so without
  it the high face of each block is drawn as an internal surface and
  contour normals there are one-sided. Under a volume, the extra layer
  cracks the image. For speed on large image data, contour with
  `FlyingEdges3D` (the `AcceleratedAlgorithms` plugin), not Contour, whose
  `FastMode` ParaView 6.0 ignores, and give GhostCells only the arrays the
  pipeline draws (`sites/shaheen/README.md`, "Catalyst reader
  performance"). Pin colour maps (`AutomaticRescaleRangeMode =
  "Never"`): rescaling to each run's range makes the same data render
  differently per rank count.
* **Ascent.** Set `samples` on volume plots, about 9 per cell along the
  diagonal (1000 for L = 64). The default of 100 bands, and streaks at
  block faces differently for each rank count. Ascent strips ghost cells
  before rendering, so meshes show no internal faces.
* **Kombyne-lite.** Give pseudocolor a `minimum` and `maximum`; Kombyne
  otherwise uses the current data range, which differs between rank
  counts. Its iso surfaces keep a faint one-sided normal at block faces
  (0.012% of pixels above); there is no GhostCells equivalent. This is a
  known exception, accepted 2026-11-08: the lines are within the render
  check's 0.1% budget and hard to see at publication size. Removing them
  would take a ghost layer on both sides of every block for Kombyne alone,
  that is more memory and a second exchange for one backend, which is not
  worth it. Revisit if a figure shows the lines. Kombyne slices show the
  same thing at scale: faint dark lines along block faces (seen on Ibex at
  1024^3 on 64 ranks, #71). Same cause, same exception.
* **Slices** exactly on a grid plane two ranks share are drawn by both.
  Place them between grid planes (the shipped scripts use 3.25, not 3.2).

Headless rendering: the ParaView 6.2 source build and the Kitware binaries
both render through EGL without an X display. Set
`VTK_DEFAULT_OPENGL_WINDOW=vtkEGLRenderWindow` (and pass it to the ranks,
`mpirun -x VTK_DEFAULT_OPENGL_WINDOW`), or give pvpython
`--opengl-window-backend EGL`. EGL and X images are pixel-identical.

## Debugging seams

The ghost volume test (README, Testing) is the first tool. It prints each
backend's cell count per rank count. Read a failure as follows:

| Symptom | Likely cause |
| :--- | :--- |
| count grows with ranks | ghost cells are not being skipped: wrong field name or value convention, or a reader that does not know the mask (Kombyne exports) |
| count shrinks with ranks | a gap: the block does not include the cells bridging to the next rank |
| count right, volume off beyond 1e-6 | the spacing differs from the shared description |
| Ascent differs from the rest | expected: Ascent's threshold keeps a cell if any corner is in range, the others need every corner. Compare Ascent with the ADIOS2 any-corner count before suspecting its adaptor. The compare test does this only when ADIOS2 (with `bpls`) is also enabled; in an Ascent-only build nothing checks Ascent's count against another backend |
| one backend differs from the rest | that adaptor diverged from `mesh_blueprint.h`; compare its tree or objects with `describe()` |

The test counts cells and volume, not positions, so a block moved by a
wrong origin can pass it. Check origins in the images (Rendering) or by
comparing each block's bounds with `describe()`.

Then look at the images: the render check (Rendering, above) keeps each
backend's 1-rank and 4-rank images side by side in the build tree. Read
its failures as follows:

| Symptom in the 4-rank image | Likely cause |
| :--- | :--- |
| a plane-shaped face or dark wedge inside a surface | a surface filter without ghost cells on every side (ParaView: add GhostCells before it) |
| thin shading lines on a contour at block faces | one-sided normals at the high face (the same fix; Kombyne has none) |
| a crack through a volume at block faces | a GhostCells filter under a volume, or too few volume samples (Ascent) |
| the whole picture shifted or recoloured | colour ranges rescaled per run, or a block origin off (the pre-#21 shift) |
| a slice drawn twice | it lies exactly on a grid plane two blocks share; move it between planes |

## Building against the workstation SDKs

Presets keep every backend off. Turn each one on in your
`CMakeUserPresets.json` (README, Build):

| Backend | CMake | Workstation path (KW61316) | Run-time environment |
| :--- | :--- | :--- | :--- |
| Catalyst | `ENABLE_CATALYST=ON`, `catalyst_DIR` | `~/packages/paraview-src/build_6.2.0/install/lib/cmake/catalyst-2.0` | `catalyst_lib_path` in the settings, or `CATALYST_IMPLEMENTATION_PATHS=<install>/lib/catalyst` and `CATALYST_IMPLEMENTATION_NAME=paraview` |
| Ascent | `ENABLE_ASCENT=ON`, `Ascent_DIR` | `~/packages/ascent/build/install/ascent-checkout/lib/cmake/ascent` | `ascent_options.yaml` and the actions file in the run directory |
| ADIOS2 | `ENABLE_ADIOS2=ON`, `ADIOS2_DIR` | `~/packages/adios-insitu/adios2-build-pv62/install/lib/cmake/adios2` | `adios2.xml` named by `adios_config` |
| Kombyne-lite | `ENABLE_KOMBYNELITE=ON`, `kombynelite_DIR` | `~/packages/kombynelite-v1.5-linux-x86_64/lib/cmake/kombynelite` | the YAML named by `kombynelite_script_path` |
| Kombyne through the API stub | `ENABLE_KOMBYNE_STUB=ON`, `KOMBYNE_STUB_DIR` | a checkout of [kombyne-stub](https://github.com/Intelligent-Light/kombyne-stub) | the same, and the directory of `libkombyne.so` in `LD_LIBRARY_PATH` |
| PVTI | always built | (VTK from the same ParaView build) | none |

Other options:

* Ascent and Kombyne cannot be enabled together.
* Add `ENABLE_TIMERS=ON` for the performance log's timers.
* Add `GS_COUNT_ALLOCATIONS=ON` together with `ENABLE_TIMERS=ON` for allocation counts (test builds only; configuring fails without timers).
* Set `GS_PVPYTHON` to run the ghost volume test's readers, the PVTI
  render check and the PVTI parallel read test (which uses the pvbatch
  next to it, or `GS_PVBATCH`).

ADIOS2 on the workstation. The older install in `adios2-build/install`
uses the system's serial HDF5, which needs the system libcurl. The
ParaView install directory holds the superbuild's own libcurl, and the
linker finds that one first through VTK's `-rpath-link`, so ADIOS2-only
builds and the analysis reader failed to link (unresolved `curl_*` symbols
in `libhdf5_serial`). Building ADIOS2 against ParaView's HDF5 instead does
not work either: Ascent ships its own serial HDF5 with the same soname
(`libhdf5.so.310`), and a process loads only one of the two.

The ADIOS2 in `adios2-build-pv62` (2.9.1) is built against ParaView 6.2's
Catalyst, without HDF5. The miniapp uses only the BP5 and SST engines, so
nothing is lost. With it every combination links and passes its tests:
ADIOS2 alone, ADIOS2 + Ascent + Catalyst with the analysis reader, and
ADIOS2 + Kombyne + Catalyst. SST in transit (4 simulation ranks streaming
to 2 analysis-reader ranks rendering with Ascent) runs end to end. Its
configuration:

```bash
PV=~/packages/paraview-src/build_6.2.0/install
cmake -S ADIOS2 -B adios2-build-pv62 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX=$PWD/adios2-build-pv62/install \
  -DADIOS2_USE_MPI=ON -DADIOS2_USE_HDF5=OFF -DADIOS2_USE_Catalyst=ON \
  -Dcatalyst_DIR=$PV/lib/cmake/catalyst-2.0 \
  -DADIOS2_USE_SST=ON -DADIOS2_USE_DataMan=ON -DADIOS2_USE_Fortran=ON \
  -DADIOS2_USE_Python=ON -DADIOS2_USE_PNG=ON -DADIOS2_USE_BZip2=ON \
  -DADIOS2_USE_ZeroMQ=OFF -DADIOS2_USE_ZFP=OFF -DADIOS2_USE_SZ=OFF \
  -DADIOS2_USE_CUDA=OFF -DADIOS2_USE_Kokkos=OFF -DBUILD_TESTING=OFF \
  -DADIOS2_BUILD_EXAMPLES=OFF \
  -DCMAKE_INSTALL_RPATH="$PWD/adios2-build-pv62/install/lib;$PV/lib"
```

`PV` is the ParaView 6.2 install. The ADIOS2 HDF5
engine can come back once Ascent is built against ParaView's HDF5 (one
HDF5 in the process, #59), for example with the GPU Ascent build in phase 4.

## Reading the performance log

Every backend reports into the same record (README, Performance):

| Timer or counter | Meaning |
| :--- | :--- |
| `wrap` | building the backend's description of the data. Microseconds when zero-copy, longer when copying (ADIOS2 default and span modes, and PVTI's gather since #181) |
| `execute` | the backend's own work |
| `io` | data written or moved, where the backend lets us separate it (PVTI, ADIOS2, Ascent's manual relay save) |
| `halo` | the solver's exchange, plus the refresh before each output step |
| `allocs_*` | heap allocations, in builds with the counter |

Use `scripts/perf_report.py` to put runs of different backends side by
side. Every backend sees the same data, at the same steps, with the same
ghost rule. For the cost of a whole backend call, compare `write_step`
(in each run's `summary.json` and step records; `perf_report.py` does not
tabulate it yet). It is timed on output steps only, so the per-call cost is
`write_step` total divided by the number of output steps, or the mean over
the output-step records. The summary's `per_step_ms_mean` spreads it over every
step, so it is plotgap times smaller than the cost of one call.
`wrap + execute + io` covers only the timed phases (PVTI sets up its source
before the timed write, Kombyne frees pipeline data after `execute`).
Individual phases need each backend's definition: Catalyst and Kombyne
write their files inside `execute`, so an `io` of 0 there does not mean no
I/O, while PVTI and ADIOS2 report their writes as `io`. And compare like
work: a Catalyst script that renders an image and PVTI writing data files
are different jobs, so a time difference between them is not a backend
difference unless the outputs are equivalent.
