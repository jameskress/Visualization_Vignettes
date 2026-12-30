# In Situ Visualization Vignettes at KAUST

Executable vignettes that exercise the *coupling* between a simulation and an
in situ backend — the adapter layer, the ghost/topology contract, the
trigger logic, and the failure behaviour — rather than the rendering that
sits downstream of it.

The ParaView and VisIt vignettes answer *"how do I make this picture?"*.
These answer *"is the data I handed the backend actually the data I meant,
and what happens when something goes wrong?"* Every vignette here is a test
first and an example second: it exits non-zero when its contract is violated.

---

## Why these exist

An audit of `Miniapps/gray-scott` found that the coupling layer, not the
rendering, is where the defects live:

| Symptom found in the miniapp | Vignette that would have caught it |
| --- | --- |
| Adapters call `Node::set()` (deep copy) where `set_external()` was intended, and materialise the field 2–3× per output step | `is00_zeroCopyAdapter` |
| Subdomain origins nudged with an integer-division fudge, correct only when `L % nranks == 0`; ghost layer dropped entirely (fixed when every writer moved to the shared builder, #21; `tests/ghost_volume` checks each backend, #24) | `is01_ghostCorrectness` |
| Output gating duplicated between `main.cpp` and `writerKombyne.cpp`, able to disagree | `is02_thresholdTrigger` |
| `catch (...) {}` around the actions-file load: a missing YAML means *no visualization at all*, silently | `is03_inTransitFailover` |
| `if (!sim.size_x) return;` before a collective call — a rank with an empty subdomain deadlocks the job | all of them (`Checks::check_all` is collective by construction) |

---

## Layout

```
In_Situ_Vignettes/
├── README.md                     # this file
├── CMakeLists.txt                # standalone build tree; registers CTest cases
├── cmake/                        # shared backend-discovery modules
├── common/
│   └── insitu_harness.h          # GhostedBlock, rss_kb(), collective Checks
└── isNN_<name>/
    ├── CMakeLists.txt            # add_insitu_vignette(...) — one call
    ├── isNN_<name>.cpp           # the vignette
    ├── isNN_validate.py          # independent verdict on the emitted log
    ├── isNN_actions.yaml         # Ascent actions   (when a backend is driven)
    ├── isNN_catalyst.py          # Catalyst script  (when a backend is driven)
    ├── run_local.sh              # developer workstation entry point
    ├── isNN_ibex_runScript.sbat  # cluster entry points, matching the
    ├── isNN_shaheen_runScript.sbat  #   convention in the PV/VisIt vignettes
    └── Testing/
        └── Baseline/             # only for vignettes that render
```

Two rules keep this tree usable:

1. **A vignette never links the miniapp.** Simulation-shaped data comes from
   `common/insitu_harness.h`. A vignette that needs `gray-scott` to compile
   cannot be used to debug `gray-scott`.
2. **A vignette owns its verdict.** It exits non-zero on failure. Nothing
   downstream has to diff an image or scrape a log to find out whether it
   worked — though `isNN_validate.py` does re-check the log independently,
   so a vignette that starts exiting 0 while printing `FAIL` is still caught.

---

## The initial five

### `is00_zeroCopyAdapter` — implemented

Proves that handing the simulation's buffer to Conduit is free. The checks,
each made on every rank: pointer identity of both fields under `set_external`; aliasing (a
write through the sim buffer is visible through the node); up to 20 published
meshes held at once cost at most 1 MiB, or a quarter of as many deep copies if
that is less (the copies are measured too); memory stays flat over N publish cycles; and `blueprint::mesh::verify`.

Memory is read from `/proc/self/smaps_rollup` after a warm-up, because the
first publish brings about 1 MiB of Conduit's code into memory and the usual
`VmRSS` figure lags behind. `--fault=copy`, `--fault=copy-one` (one
field of the two) and `--fault=leak` put a deep copy and a leak back, and CTest
runs each expecting the matching check to fail. A sanitizer build skips the
memory checks and these three cases, because AddressSanitizer holds freed memory back.

Needs Conduit and MPI only — no renderer, no display, no GPU. This is the
vignette that still runs when the graphics stack is broken.

```bash
cmake -S In_Situ_Vignettes -B build-insitu -DConduit_DIR=<...>/lib/cmake/conduit
cmake --build build-insitu -j
ctest --test-dir build-insitu --output-on-failure
```

CI runs these tests for every change to the `is*` vignettes, their build file
or the shared header (`.github/workflows/insitu-vignettes.yml`).
`bash .github/scripts/ci_insitu_vignettes.sh` does the same on your machine,
and builds the Conduit it needs.

### `is01_ghostCorrectness` — implemented

**What you will learn:** how to describe one rank's block of a decomposed grid
to an in situ backend (a Blueprint uniform mesh over the full ghosted array,
origin at `(offset - 1) * spacing`), the ownership rule that makes the pieces
fit with no seams or overlaps (a cell belongs to the rank that owns its low
corner, so cells whose low corner is in the low halo are ghosts), and why the
halo must be exchanged before the backend reads it.

A smooth periodic field on a 37-point grid (a prime, so no rank count divides
it) is decomposed over 1, 2, 3, 4 and 8 ranks with the uneven split in
`insitu::Decomposition`, its halo filled by `insitu::exchange_halos`, and
published as the miniapp's shared builder does
(`Miniapps/gray-scott/simulation/mesh_blueprint.h`). Read back from the
published tree alone, the checks are: every global cell is owned exactly once;
every halo point holds its neighbour's value; the cells with every corner below
a threshold, over owned cells only, match a one-rank count on the full grid
exactly and its volume to 1e-12; and Blueprint `verify` passes.

The miniapp's writers had both defects this targets (an integer-division
origin shift and one ghost layer too many); they were fixed by the shared
builder (#21) and are checked per backend by `tests/ghost_volume` (#24). Each
can be put back with `--fault=origin`, `--fault=mask` or `--fault=halo`, and
CTest runs those cases expecting them to fail, so the checks are seen to catch
what they are for. With `INSITU_ENABLE_ASCENT=ON` the tree is also contoured
and rendered, one image per rank count (`is01_np<N>.png`): on 28 Nov 2026 the
1, 2, 3, 4 and 8-rank images differed in under 0.01% of pixels, at the
contour's silhouette, while a `--fault=halo` run showed seams at every rank
boundary.

```bash
In_Situ_Vignettes/is01_ghostCorrectness/run_local.sh            # 3 ranks
RANKS=8 In_Situ_Vignettes/is01_ghostCorrectness/run_local.sh --fault=halo
```

Ascent's CMake package needs CMake 3.23 or newer to configure.

### `is02_thresholdTrigger` — next

Data-driven output: publish every step, but only *render* when a field
statistic crosses a threshold. Asserts that the trigger fires on exactly the
expected step set, that the decision is identical on every rank (a
rank-local trigger decision splits a collective call and hangs), and that the
non-firing steps cost approximately nothing.

Replaces the fixed `plotgap` gating that currently lives in two places at
once — `main.cpp:325` and again in `writerKombyne.cpp:65`.

### `is03_inTransitFailover` — next

Launch producer and consumer as an MPMD pair over ADIOS2/SST. Then break it
on purpose: kill the consumer mid-stream, start the consumer before the
producer, point at a missing actions file, and give the consumer more ranks
than the global extent has planes. Assert the producer survives, that a
`QueueFullPolicy` of `Discard` really discards, and — the point of the
vignette — that every one of those failures produces a diagnostic instead of
a silent no-op.

The last case is a live bug: `ReadRepartition` in `adios_reader.cpp:178`
computes `slab_size = global_dims[0] / size`, which is 0 when ranks outnumber
planes, and then adds an overlap plane on top of it, producing an
out-of-range selection.

### `is04_liveSteering` — next

Bidirectional coupling: the backend writes a parameter back to the running
simulation (a reaction-rate change, a pause, a request for a different
extract) and the simulation picks it up at a step boundary. Asserts that
every rank observes the same steering value at the same step, and that a
steering channel that goes away leaves the simulation running rather than
blocked.

---

## The Gray-Scott in situ vignettes (gsNN)

The isNN vignettes above test the coupling on synthetic data. The gsNN
vignettes are worked examples on a real simulation: each runs the built
Gray-Scott miniapp (`Miniapps/gray-scott`) with an in situ backend, so they
teach what a user does with their own code. They run the miniapp's
executable and never link it, which keeps rule 1 above. Each has settings
files, an actions file per backend, a README lesson, `run_local.sh` and the
site `.sbat` scripts, and a `gsNN_validate.py` that owns the verdict and
writes the usual results JSON. `common/gs_vignette.py` holds what they
share. The plan is #170.

| Vignette | Lesson | Status |
| :--- | :--- | :--- |
| [`gs01_firstInSituImage`](gs01_firstInSituImage/README.md) | one picture every N steps, with Ascent and with Catalyst | implemented |
| [`gs02_postHocVsInSitu`](gs02_postHocVsInSitu/README.md) | the same pictures from files with pvbatch, and in situ with Catalyst | implemented |
| [`gs03_guiToCatalyst`](gs03_guiToCatalyst/README.md) | build the picture in the ParaView GUI, export the Catalyst script, run it in situ | implemented |
| [`gs05_dataReduction`](gs05_dataReduction/README.md) | save a slice instead of the whole grid, and check it | implemented |
| [`gs09_spotCounting`](gs09_spotCounting/README.md) | count and measure the pattern's spots while it runs, right on any number of ranks, and check the count from files | implemented |
| [`gs12_hybridReduceThenPostHoc`](gs12_hybridReduceThenPostHoc/README.md) | save a surface and a slice in situ, then draw from them as often as you like | implemented |

```bash
cd In_Situ_Vignettes/gs01_firstInSituImage
GS_BIN=/path/to/gray-scott ./run_local.sh
```

The build must have the checkout's gray-scott source. Every run's
`metadata.json` records the commit its gray-scott was built from, and each
verdict compares it with the checkout's commit, found much the same way: the
commit a `git archive` export carries, else git (asked from the tree alone,
so `GIT_DIR` and its kin are ignored, and only when the commit git checks
out holds the miniapp's `cmake/gs_build_info.cmake` at its path, not merely
staged: a copy inside another, unrelated checkout is not that checkout's
commit), else the `GS_SOURCE_COMMIT` environment variable. For the checkout,
that variable stands in only when git knows nothing of the tree (git not
installed, no repository, including one hidden by `GIT_CEILING_DIRECTORIES`
or a filesystem boundary, or one that does not hold the tree, with or
without a commit of its own); when git refuses it (such as the tree staged
in a repository with no commit yet, where the staged tree is all git has,
unlike one with commits whose HEAD simply lacks the tree; a clone another
account owns: "dubious ownership", or a `.git` link to a repository that is
gone, or an index git cannot read when HEAD does not hold the tree, so that
only the index could), the check fails with git's reason, so a
value left over from an export build cannot pass a stale build. (The build
takes the variable whenever git gives no commit; a stale value there passes
the check when that commit's source is the checkout's.)

When the two commits differ, git compares the gray-scott source in them:
everything in `Miniapps/gray-scott` but its `sites/`, `docs/`, `img/` and
`tests/`, its `.md` files and its `.gitignore`. The same source passes, so a
new commit that changes only documents, vignettes or tests needs no new
build. If a site's build scripts differ (the files directly in
`sites/<site>/`, and its `patches/`, documents aside), the verdict warns and
names the site: they set the modules and the ParaView a build uses, which
the check does not look at. The run fails the check "the build matches the
checkout", and the message names both commits, when

- the source differs (the message names files);
- the clone does not have the build's commit (`git fetch`, or
  `git fetch --unshallow` in a shallow clone, may bring it), or has more
  than one that starts with a short `GS_SOURCE_COMMIT`;
- git cannot compare the two, as in a partial clone made without the
  directory listings of older commits (`--filter=tree:0`): the verdict never
  uses the network, and the message gives the command that fetches them;
- there is no git history to compare with, as in a `git archive` export:
  there the two commits must be the same.

Then rebuild with your site's script in `Miniapps/gray-scott/sites/` (or, on
your own machine, the CMake presets;
[Build](../Miniapps/gray-scott/README.md#build)), or run from a checkout of
the build's commit, and run again. A build that recorded no commit fails the
check too. The check reads the finished runs, so a stale build is found
after the launches, not before them.

A matching commit is not proof of a clean tree. Uncommitted edits do not
fail the check; the verdict warns about them, in its output and its results:
gray-scott was built with edits to tracked files somewhere in the
repository, this checkout has edits to tracked files of the miniapp's source
(as above) that the build may not have, or git cannot say whether it has.
Files git does not track are not looked at, and an export or a copy has no
git to ask, so its edits are not seen at all.

After the simulation the launcher writes `gs_build.json` in the run
directory: the commit, `describe` and dirty state from the run's
`metadata.json` (under the run's `perf_dir`, which must be inside the run
directory, as the launcher clears only that; it refuses another before it
deletes the last run or starts the new one), the binary's directory
(`install`), and the `modules` of the build's own `build-provenance.json`
(`provenance`, its path). The binary is the file the gray-scott path
(`--gs-bin`, `GS_BIN_<VARIANT>`, which is `GS_BIN_CATALYST` for the export
variant, or `GS_BIN`) resolved to when the run was launched, so a symlink
repointed during the run changes neither it nor the ParaView that the
Catalyst, export and post hoc steps load. Its record is looked for in its directory and that directory's parent, just before the launch: one
that a later install writes during the run is not used. A record counts only
when it is gray-scott's (or names no component), records the same commit,
and its `programs` object gives the binary's SHA-256 under the binary's
file name (the Shaheen build script's records do). A record without that
object, as older records are, never counts: another install of the same
commit could have written it. A binary whose contents changed while the
run was on (rebuilt in place, say) gets no record, and so does one that
cannot be read; a `chmod` or a new hard link changes nothing. Without a record that counts,
`provenance` and `modules` are null.

A launch that cannot start (a wrong setting, no launcher, no ParaView)
stops before the last run's directory is deleted, so its results stay. The
verdict of the refused launch fails without reading them.

---

## Adding a vignette

```cmake
# In_Situ_Vignettes/is0N_myVignette/CMakeLists.txt
add_insitu_vignette(is0N_myVignette
  SOURCES is0N_myVignette.cpp
  LIBS    conduit::conduit conduit::conduit_blueprint ascent::ascent_mpi
  RANKS   1 2 4          # one CTest case per rank count
  ARGS    --size=32
)
```

then add `add_subdirectory(is0N_myVignette)` to `In_Situ_Vignettes/CMakeLists.txt`.

Use `insitu::Checks` for every assertion. It reduces across the communicator,
so a failure on one rank is a failure on all of them and no rank takes a
different branch into a collective call.

---

## In situ at KAUST: the options

The overview of the in situ options at KAUST (why use in situ, the Gray-Scott
miniapp, and Inshimtu, Catalyst, Ascent, ADIOS2, Libsim and VTK-m) is now its
own page, [In Situ Visualization at KAUST](https://github.com/jameskress/Visualization_Vignettes/blob/master/In_Situ_Vignettes/In_Situ_At_KAUST.md),
which the KSL user docs also show.
