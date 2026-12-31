# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Highlights since 1.0.0

Merged since 1.0.0 (March to November 2026; extend this list up to the
release's last PR when cutting it). The sections
after this one keep the detailed notes from the local validation work.

**Gray-Scott miniapp**
- A core library with CTest numerical regression on 1, 2 and 4 ranks, CMake
  presets, a sanitizer preset with clean ASan/UBSan runs, and reproducible
  noise from seed, step and global position (#47, #50, #53, #54).
- One shared Blueprint mesh and ghost rules for every in situ backend
  (Ascent, Catalyst, Kombyne-lite, PVTI, ADIOS2), with zero-copy checks,
  per-step allocation counts and backend render checks (#62 to #67).
- The in transit analysis reader: an ADIOS2 writer backend, deferred reads,
  brick decomposition with shared planes exchanged between readers (now the
  default), persistent field buffers, and engine parameters read from the
  XML (#81, #91, #103, #110, #111, #119).
- A structured performance log for every run, one step file per node,
  opt-in telemetry (power, NIC, Darshan), the SST write-path split (EndStep
  barrier and delivery latency), and provenance, platform and network
  placement recorded for every run (#56, #109, #115, #122, #124).
- Start-up marks in the performance record (schema 5): when the fastest and
  slowest rank started the process, returned from MPI_Init and from the
  communicator split, finished set-up (with any restart read), opened the
  backend and reached the loop, and rank 0's first step and first output,
  in the simulation; the same six start-up marks in the in transit reader
  (#255).
- A run with `kombyne` output stops with an error when Kombyne cannot be used
  (no readable pipeline file, a failed start or an error it returns at a step); it used to
  end with exit code 0 and no images. `ENABLE_KOMBYNE_STUB` builds the same
  writer on the public Kombyne API stub, which loads `libkombyne.so` at run
  time; the Kombyne-lite build is unchanged.
- Docs written for people: a rewritten README, a getting-started guide, a
  tested Docker quick start, and `docs/in-situ-backends.md` (#49, #68, #87,
  #105).

**Vignettes**
- ex13 ReadYourData, the first teaching vignette, in ParaView and VisIt: read
  a headerless raw binary file, a NumPy `.npy` array and a CSV of points,
  and check the bounds, counts and value range against what was written
  (#173).
- ex14 SliceClipProbe, in ParaView and VisIt: slice, clip and sample along a
  line, with the samples saved to a CSV the suite compares and to a chart
  (#174).
- ex15 DerivedFields, in ParaView and VisIt: calculator, gradient,
  vorticity and Q-criterion on a vortex whose values are known exactly, plus
  the zero curl of ex04's gradient field (#176).
- `vignettes.json`, a catalogue of every vignette (level, tasks, data,
  scale, concepts, synonyms, thumbnail, run command per site) for search and
  for AI assistants; `check_submission.py` refuses a vignette without a
  complete entry (#171).
- gs01 FirstInSituImage, the first Gray-Scott in situ vignette: the
  simulation draws one picture every 100 steps with Ascent and with ParaView
  Catalyst; the verdict checks the steps drawn, blank images, the final
  picture across rank counts and against the baseline, and reports
  simulation and picture cost from the miniapp's performance log (#185).
- gs02 PostHocVsInSitu: the same pictures from .pvti files with pvbatch and
  in situ with Catalyst, drawn by one shared pipeline; the verdict checks
  the two match and reports bytes written and time to every picture (#186).
- gs03 GuiToCatalyst: gs01's Catalyst picture built in the ParaView GUI on
  one saved step and exported with File > Save Catalyst State; the
  simulation runs the checked-in export and one this site's ParaView makes
  from the saved state before the run, and the verdict checks both draw
  gs01's picture on every rank count. The README shows the Ghost Cells
  filter the GUI never asks for and the shading seams without it (#190).
- gs05 DataReduction: Ascent and Catalyst save one slice every 100 steps
  instead of the whole grid; the verdict reads the slices back and checks
  they cover the plane once and match across rank counts and between the
  two libraries (#187).
- gs12 HybridReduceThenPostHoc: Catalyst saves a surface and a slice every
  100 steps and pvbatch draws two different pictures from them afterwards;
  the verdict checks that the first is the picture drawn in situ, at every
  step, and that every rank count saves the same number of cells.
  `gs_vignette.py --posthoc-look` draws again from a finished run. The in
  situ suite now fails for any final image without a baseline, not only for
  one named after a backend (#277).
- The gsNN verdicts check the build: a run fails when its gray-scott was
  built from other source than the checkout's. Another commit passes when
  git shows the same gray-scott source in both; without git history (an
  export) the commits must be equal. A site whose build scripts differ and
  uncommitted edits are warned about, and each run directory gets
  `gs_build.json` with the build's commit and install, and its module set
  when the build's own `build-provenance.json` lists the binary's digest
  (null otherwise, as for every install built before this change, until it
  is rebuilt). The Shaheen build record now takes a `git archive` export's
  commit, or `GS_SOURCE_COMMIT`, as the miniapp does; neither takes the
  commit of an unrelated checkout around a copied tree.
  `build-gray-scott.sh` takes the install prefix only as its own argument:
  it refuses CMake arguments that set or remove `CMAKE_INSTALL_PREFIX` (or
  `--install-prefix`), and stops before building if CMake recorded another
  prefix. The Shaheen build scripts stop if `DESTDIR` or
  `CMAKE_INSTALL_MODE` is set, and gray-scott's record lists only the
  programs its own install put there. Two gray-scott builds cannot use one
  prefix or build directory at the same time, and a record withholds values
  that look like a token, a password or a key, or whose names do (#182).
- gs09 SpotCounting: a Catalyst script counts and measures the pattern's
  spots in situ every 100 steps, with Threshold and Connectivity, and saves
  two small tables; the verdict checks them against a recount from the saved
  grid and between rank counts. The README shows what adding up per-rank
  counts and leaving the ghost cells in would give (#274).
- Shaheen and Ibex: `build-gs-catalyst.sh` builds Gray-Scott for these
  vignettes against the site's ParaView 6.2.1 of December 2026, and
  `MODULES-catalyst.sh` loads that build whatever the module's default is.
  The Ibex files named the build before, and no longer loaded. On Ibex's
  CPU nodes, `MODULES-ascent.sh` now finds its Open MPI and GCC, and
  `build-gs-ascent.sh` builds the checkout it is in, not a fixed one; Shaheen
  has a `MODULES-ascent.sh` too (#170).
  On any machine, Gray-Scott's CMake now also refuses an ADIOS2 other than
  ParaView's when ParaView's is installed apart from it (#182).

**Regression suite and dashboard**
- Baselines and recorded performance for ParaView 6.2.1 and VisIt 3.5.0 on
  the workstation, Ibex (CPU and six GPU types) and Shaheen III (#95 to #102).
- Trustworthy CPU and memory figures (PSS locally, Slurm accounting under
  srun), `--repeat N` judged by the median, and the host environment in each
  record (#104, #125).
- The results dashboard, published at
  <https://jameskress.github.io/Visualization_Vignettes/dashboard/>, with drift
  warnings, a tool-version axis, like-for-like vignette revisions and retired
  configurations (#107, #112, #116).
- On Shaheen and Ibex the Catalyst runs of the gsNN vignettes start with the
  suite's own Python: the ParaView module's `PYTHONPATH` no longer stops the
  launcher or the verdict, and Gray-Scott still gets it.
  `python -E test_suite.py` now starts `run_tests.py` with `-E` too (#311).

**Docker image and CI**
- The image moves to ParaView 6.2.1, ADIOS2 `release_213` at 8d7270164 and
  Ascent 0.9.6 (#6, #127).
- CI runs only what a change can affect, runs pre-commit on changed files,
  and builds the arm64 image natively on GitHub's hosted arm64 runner, off
  the shared self-hosted runner (#58, #70, #89, #121, #129).
- The image's Ubuntu base is pinned by digest, so a refreshed `ubuntu:22.04`
  tag no longer forces a full rebuild; the digest is moved on purpose.
- Everything under `/app` in the image is writable whatever `HOST_UID` is, so
  vignettes also run in place there, not only from a copied folder.
- Commits are scanned for passwords, tokens and keys (gitleaks), at commit
  time by the pre-commit hooks and for every commit of a pull request in the
  Lint job (#291).

**Paper 2 tooling (Shaheen III)**
- The experiment generator, orchestrator and large-run tools, with SST
  transport and launch options, scaling matrices, phase timestamps and
  per-job limits (#82, #84, #90, #94, #118).


### Local validation notes

Local validation of both suites against ParaView 6.1.0, VisIt 3.4.2 and
VisIt 3.4.1, before taking them to Shaheen. `Testing/LOCAL_VALIDATION.md`
carries the measurement behind each item below.

### Added
- `Testing/prepare_machine.py`: one idempotent command for every generated
  fixture, with `--check` as a job-script preflight. `test_suite.py` runs it
  before starting and refuses on a stale fixture, because every way those
  fail looks like a regression in a vignette rather than a setup problem.
- `data/make_time_series.py`: an XML time series carrying real `TIME` and
  `CYCLE`. The shipped `varying*.vtk` series carries neither, so both tools
  had been inventing a time from the file index and agreeing by coincidence.
- `Testing/RUNBOOK.md`: one document for running the suite on a
  workstation, Ibex, Shaheen `workq` and Shaheen `ppn`, for ParaView and
  VisIt, online or air-gapped, with the setup order, the per-machine
  resource limits and a troubleshooting table.
- A vignette can report itself **skipped** when its input is absent by design.
  `ex06` is the only one: its 5.7 GB dataset is fetched by `data/fetchData.sh`
  and deliberately not committed, so a fresh clone and CI both ran it and
  failed inside the reader. It now says why and stops, no gate runs against
  it, nothing is appended to its history, the suite still exits 0, and the
  skip is listed under `skipped_tests` in the summary report.
- `Testing/make_offline_bundle.sh`: collects the five runtime dependencies as
  wheels for a target platform, because a virtualenv is not relocatable and
  copying one to another machine produces a Python that cannot import itself.
- `AGENTS.md` and `CLAUDE.md`: working notes for an assistant or a new
  contributor, in the cross-tool convention.
- `Testing/LOCAL_VALIDATION.md`: the runbook, the defect log, and the
  measurements behind the baseline decisions.
- A `.flake8` config scoping `F821` to `VisIt_Vignettes/`, where VisIt's CLI
  injects its API into the global namespace and there is no import for flake8
  to resolve against.
- `ex05` puts the cycle and the simulation time on every frame, in both suites.
- `ex12` reports `timestep`, `cycle` and `time` as three separate columns, and
  the two suites' CSVs agree column for column.

### Changed
- The Docker image moves to the Gray-Scott target stack: ParaView 6.2.1
  (`PARAVIEW_VERSION=v6.2.1`), ADIOS2 at release_213 commit 8d7270164
  (was v2.12.1), and Ascent 0.9.6 (was 0.9.5), which brings Conduit 0.9.9
  and Viskores in place of VTK-m. Ascent is built as Release explicitly,
  because 0.9.6's build script defaults to Debug.
- ParaView 6.2.0 is the reference version: the workstation baselines, the CI
  download and the Docker image (`PARAVIEW_VERSION=v6.2.0`). ADIOS2 in the
  image is pinned to v2.12.1 instead of following its default branch. ex06's
  image baseline is re-blessed for 6.2's Surface LIC rendering.
- Performance metrics: peak memory and CPU are sampled across the vignette's
  whole process tree rather than taken from `RUSAGE_CHILDREN`, which is a
  high-water mark that never falls. `metrics_schema` is bumped to 4, and the
  performance gate and the plots both refuse to compare across that boundary.
- `Testing/plot_metrics.py` rewritten: one panel per configuration against its
  own run number rather than every configuration on a union-of-timestamps
  axis, a latest-run bar chart beside it, and the schema boundary drawn rather
  than hidden.
- `output/` is cleared before every local run, so a stale file cannot be
  counted or blessed.
- Generated fixtures (`data/topologies/`, `data/varying_series_xml/`,
  `ex11_state.pvsm`, `ex11_visit.session`, `ex11_series.visit`) are no longer
  committed. They are version-locked or path-locked and none announces a
  mismatch; `prepare_machine.py` rebuilds them per machine.
- `ex09` draws the input surface underneath a lower-dimensional contour, so
  the polydata frame shows the mesh rather than a hairline on empty space.
- All VisIt baselines re-blessed. `ex06`'s is blessed at the eight ranks its
  `.sbat` scripts request and disables its own image gate at any other rank
  count, because translucent geometry composites in a partition-dependent
  order.
- `data/README.md` rewritten: every dataset sorted into shipped, fetched or
  generated, with its size, which vignettes read it, and whether it can be
  copied to another machine or has to be rebuilt there.
- Every `.sbat` script passes shellcheck: the `cd` into the vignette directory
  is guarded, `source ../MODULES.sh` is annotated as resolved at run time, and
  the Shaheen scripts no longer compute a ranks-per-node value that only the
  Ibex `mpirun --map-by ppr` line ever used.
- CI prepares its fixtures before running either suite, and the ParaView
  version label follows what the job actually downloads.
- `Dockerfile` installs `pillow` and `psutil`, without which the image gate
  and the memory metric silently do not run.
- Updated links and instructions in the Miniapps README.
- Added project badges and citation information.
- Updated ParaView README for clarity on HPC usage.
- Updated ParaView baseline images to use ParaView 6.0 default backgrounds
  and colour tables.

### Fixed
- Gray-Scott and in situ vignette programs run from the build tree no longer
  look for libraries in the current directory: CMake padded their library path
  with empty entries. `cmake --install` now copies the built programs as they
  are, so the installed in situ vignettes find their libraries. The site module
  scripts and READMEs no longer leave an empty entry when `LD_LIBRARY_PATH`
  was not set.
- `is00_zeroCopyAdapter` failed on small fields with no defect: its memory check
  counted Conduit's own code, loaded by the first publish, as growth, and read
  a memory figure the kernel updates late. It now warms up first, reads the
  exact figure and compares meshes held at the same time with real copies;
  `--fault=copy`, `--fault=copy-one` and `--fault=leak` put each defect back to
  show it is caught. A new GitHub-hosted
  workflow builds and tests the in situ vignettes `is00` and `is01`, which no
  CI job did before.
- ParaView 6.2 compatibility, without changing a baseline: ex03 finds the
  contour normals under 6.2's `Gradients` name, ex05 accepts `CYCLE` as an int,
  and ex09 drops contour cells from blanked AMR cells, which 6.2's Contour no
  longer skips.
- VisIt's launcher exits 250 whether the script succeeded or not, so the
  verdict comes from the vignette's own results JSON, and only when that file
  was written after the run started.
- `-noconfig` hides 129 of VisIt's own colour tables as well as the user's;
  vignettes load what they need from the install rather than failing the plot
  asynchronously and returning `None` from every later query.
- `pvbatch` 6.1 segfaults during finalization when a render window exists and
  no display does; every rendering vignette exits through `vc.exit_vignette()`.
- ParaView's `Show()` auto-rescales a lookup table, so presets are applied and
  rescaled after it rather than before.
- `ex00`'s numeric gate had never run: the results file was resolved from the
  script name rather than the directory.
- `ex09` contoured the AMR hierarchy above its scalar range and the polydata
  surface at its own defining value, producing no geometry in either case and
  saying nothing.
- `ex12` ran the whole animation on every iteration and counted files left
  behind by a previous run.
- `ex07` queried `MinMax` on a plot carrying the Isosurface operator, so its
  "scalar range is non-degenerate" assertion could never pass.
- Animation vignettes could never pass: blessing caps at five images and the
  rest were reported as failing rather than as not baselined.

## [1.0.0] - 2026-03-05

### Added
- Expanded regression testing and vignette coverage (`ex00`-`ex12` in both
  suites), merged from `performanceRunUpdates`.

## [0.1.0] - 2025-09-16

### Added
- Initial release of the KAUST Visualization Vignettes cookbook.
- Added a `ParaView_Vignettes` section for ParaView examples.
- Added a `VisIt_Vignettes` section for VisIt examples
- Added a `Miniapps` section for in situ miniapps.
- Added `gray-scott` miniapp to demonstrate both in line and in transit in situ with Ascent, ADIOS2, Catalyst2, Kombyne, and VTK.
- Created `CONTRIBUTING.md` to guide new contributors.
- Docker support (`Dockerfile` and GitLab CI runner updates) for creating a consistent build environment.
- Initial integration for ADIOS2, Ascent, and ParaView Catalyst for in situ processing.
- Kombyne performance plotter and integration with the miniapp.
- Visualization scripts for gray-scott examples.
- Test suite functionality to run specific unit tests.
- `LICENSE` file.

### Changed
- Refactored analysis code and updated examples to be consistent across different in situ technologies.
- Updated numerous `README` files with improved documentation for testing, miniapp execution, and Docker usage.
- Modified `.gitlab-ci.yml` to use stable CI images and add CI jobs.
- Updated movie generation script (`createMovieFromImages.sh`).

### Fixed
- Corrected an invalid path in the SLURM batch script for the `VisIt_Vignettes/Interactive_Ibex` example.
- Movie generation script now works correctly with images of odd dimensions.
- Test suite now returns a proper error code on test failure.
- Improved error messages for clearer test failure analysis.
