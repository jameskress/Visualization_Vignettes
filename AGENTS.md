# AGENTS.md

Working notes for an AI coding assistant, or for a human who has not been
here before. `AGENTS.md` is the cross-tool convention; `CLAUDE.md` points
here so there is one file to keep current rather than two to keep in sync.

This file is the short version. The reasoning, the measurements and the
defect log live in `Testing/LOCAL_VALIDATION.md`, and the harness reference
lives in `Testing/README.md`. Read those before changing behaviour; read this
before changing anything.

---

## What this repository is

Two parallel suites of sixteen vignettes each, `ParaView_Vignettes/ex00..ex15`
and `VisIt_Vignettes/ex00..ex15`, run by one harness in `Testing/`. They serve
two purposes at once, and both matter:

1. **Regression testing** across ParaView and VisIt versions, machines
   (workstation, Shaheen, Ibex) and rendering backends (GPU GLX, Mesa, EGL).
2. **Demonstration.** Users read these to see how each tool does a thing, and
   to compare the two. A vignette that passes its gates while showing nothing
   useful has half failed. ex09's polydata frame was a hairline on black for
   exactly that reason, and it counted as a defect.

When those two purposes pull in different directions, say so rather than
quietly optimising for the gates.

---

## Before you run anything

```bash
export PARAVIEW_PATH=/path/to/paraview/bin      # or module load
export VISIT_PATH=/path/to/visit/bin
python3 Testing/prepare_machine.py              # build what is missing
```

Four of the suite's inputs are **generated per machine and not committed**,
and none of them announces a mismatch when it is wrong:

| Fixture | Locked to |
| :--- | :--- |
| `data/topologies/` | a ParaView major.minor |
| `ParaView_Vignettes/ex11_pvStateVerification/ex11_state.pvsm` | a ParaView major.minor |
| `VisIt_Vignettes/ex11_visitStateVerification/ex11_visit.session` + `ex11_series.visit` | a VisIt version, and absolute paths |
| `data/varying_series_xml/` | its source series in `data/varying_data/` |

`test_suite.py` now runs `prepare_machine.py --check` as a preflight and
refuses to start when any of them is stale. `--skip-preflight` exists; it is
an escape hatch, not a default.

---

## Running, blessing, recording

```bash
cd Testing

# normal run
python test_suite.py ../ --test_type ParaView --paraview_version 6.2.0 \
  --machine_name KW61316.kaust.edu.sa --timeout 1800

# anything experimental
python test_suite.py ../ ... --no-metrics

# record a baseline, having LOOKED at output/ first
python test_suite.py ../ ... --test_number 9 --bless --no-metrics
```

Rules that are not negotiable:

* **`--no-metrics` on every debugging, blessing, experimenting and
  rank-checking run.** `performance_metrics_<machine>.json` is tracked in git
  and is the long-term record, not a log of everything anyone ever ran. One
  recorded run per configuration, at the end, tagged with `--run-id`, with
  `--repeat 3` so one disturbed run cannot stand for the configuration.
  `manage_metrics.py --remove-run <id> -y` undoes one precisely.
* **Never bless without looking at the images.** `--bless` is the only thing
  that creates a baseline; a missing baseline is a failure by design. A
  blessed wrong picture is invisible forever after.
* **`--machine_name` names a configuration, not a run.** One history per
  machine and rendering configuration, tool version recorded inside each
  record. That is the existing convention (`ibex-cpu`, `ibex-egl-a100`,
  `shaheen3-ppn-gpu-L40`).
* **The shared baselines are the workstation's.** Every image, numeric and
  CSV baseline under `Testing/Baseline/` was blessed on
  `KW61316.kaust.edu.sa` (ParaView 6.2.0 since Nov 2026, 6.1.0 before; GPU GLX), and the CI's Mesa runner
  passes against them. That host blesses the shared set; `--bless` from any
  other host is refused unless `--bless-shared` says it is deliberate.
* **Image baselines can be per machine; nothing else is.** Every renderer
  draws its own Surface LIC noise and Mesa shades a few levels off a GPU, so
  `--machine-baselines` judges images against
  `Testing/Baseline/<machine_name>/` (falling back to the shared file per
  image) and `--bless --machine-baselines` records them there. Once the
  directory exists it is used automatically. Bless only the images that
  genuinely differ by renderer (ex06 on `shaheen3-cpu`, 21 Oct 2026), after
  looking at them; a per-machine bless touches nothing else, and numeric, CSV
  and text baselines stay shared. A configuration that renders the same pixels
  as another uses that one's directory with `--baseline-machine` rather than a
  copy (`ibex-gpu` VisIt uses `ibex-cpu`'s): one baseline per site per renderer.
* **`metrics_schema` gets bumped whenever a recorded field changes meaning.**
  The number and its history are in `Testing/metrics.py`. The performance gate,
  the drift check, the plots and the dashboard all refuse to compare below
  `MIN_COMPARABLE_SCHEMA` (5), which is the only thing stopping a definition
  change from reading as a regression. A schema that only adds fields bumps
  `METRICS_SCHEMA` and leaves `MIN_COMPARABLE_SCHEMA` alone.
* **Code that signals a process group refuses any id of 1 or less, and its own
  group.** `killpg(1)` is `kill(-1)`: every process of the user. A test's fake
  child with `pid = 1` logged the workstation's owner out three times (15 and
  28 Dec 2026). Signal through `test_suite._signal_group` or
  `run_tests._stop_group`, give fakes a pid that cannot exist, and run a test
  that sends signals in its own PID namespace
  (`bwrap --dev-bind / / --unshare-pid --proc /proc --die-with-parent ...`). A
  test killed by a signal is diagnosed by reading the code, never by rerunning it.
* **Deleting, blessing and "succeeded" need evidence that it is safe, never the
  absence of a known problem.** Start from "not safe" and let the step that
  finished clear it: a run's stage goes only when its launcher is known to have
  ended by itself and no process of the run is left, output is blessed only when the vignette reported its end, a
  result stands only when every file came back. Lists of what can go wrong missed
  a case in three reviews in a row (#267).

---

## Things that will cost you an afternoon

Each of these was found the expensive way. They are written up with the
measurements in `Testing/LOCAL_VALIDATION.md` §4 and §4b.

**VisIt**

* `visit -cli` **exits 250 whether it worked or not** -- clean run, Python
  traceback and crashed engine alike. On Ibex it exits 0 instead, equally
  meaningless. The verdict comes from the vignette's
  own results JSON, and only when that file was written after the run started.
* **CPU and memory come from the process tree, or from Slurm.** The
  sampled tree is right for CPU (within 1% of the kernel's cgroup count) and
  memory is summed PSS. Ranks under `srun`, including VisIt's engine off a
  workstation, are outside the tree, so their numbers come from `sacct` for
  the run's job steps. `RUSAGE_CHILDREN` misses VisIt's engine and is never
  used for VisIt. `Testing/LOCAL_VALIDATION.md` §4b.15.
* **`-noconfig` hides 129 of VisIt's own colour tables**, not just the user's.
  `viridis`, `plasma`, `magma`, `Blues` all ship as `.ct` files that
  `-noconfig` stops loading. VisIt does not refuse an unknown table name: it
  accepts it, fails the plot asynchronously, and every later query on that
  plot returns `None`. Use `vc.ensure_color_table()`.
* **`getattr(visit_object, "name", default)` does not fall back.** VisIt's
  attribute objects raise `ValueError`, not `AttributeError`, and `dir()` on
  them raises too. Use `vc.visit_attr()`.
* A host profile in `~/.visit` can silently start a **different VisIt install**
  with a different engine topology. That is the other half of why `-noconfig`
  is not optional.

**ParaView**

* **pvbatch segfaults on `sys.exit()`** when a render window exists and there
  is no X display, which is every offscreen batch run. Use
  `vc.exit_vignette()`.
* **`exit_vignette(0)` returns; it does not exit.** A clean run must fall
  off the end of its script so MPI satellites are released, so the call is
  only meaningful as the last statement. Anything that must stop early, such
  as `ctx.skip()`, calls `sys.exit(0)` itself, which is safe before any
  render window exists. When `skip()` used `exit_vignette(0)`, ex06 ran on
  without its data, rendered an empty scene and overwrote its own skipped
  verdict with "ok", failing the CI image gate (run #99, 21 Oct 2026).
* **`Show()` auto-rescales a lookup table** the first time it colours by an
  array. Set the preset and rescale *after* every `Show`/`ColorBy`, or the
  rescale is silently undone. This cost a 26.5% whole-frame regression twice.
* Preset names moved in 6.1 (`Viridis (matplotlib)` -> `Viridis`) and the
  three versions in use fail differently for a name they lack. Use
  `vc.apply_color_preset()`.
* ParaView 6.2 renamed or changed three things the vignettes touch, each
  handled so 6.0, 6.1 and 6.2 all pass the same baselines: the contour
  normals of a rectilinear input are called `Gradients` (ex03), the
  `PythonAnnotation` `CYCLE` variable is an int rather than an array (ex05),
  and Contour on overlapping AMR no longer skips blanked coarse cells (ex09).
  `Testing/LOCAL_VALIDATION.md` §4.18 has the details.

* **A ParaView module can set `PYTHONPATH` to its own Python's library**
  (Shaheen, Ibex), and a Python of another version then stops with `SRE
  module mismatch`. Start any other Python with `-E` after such a module. In
  situ, leave the variable set, for the ParaView that runs inside the
  simulation (#311).

**Both**

* The legacy `data/varying_data/*.vtk` series **carries no time and no cycle**.
  Both tools synthesize one from the file index. ex05 and ex12 read
  `data/varying_series_xml/` instead, which has real values; ex07, ex10 and
  ex11 keep the legacy series on purpose.
* **ex06's VisIt baseline is blessed at 8 ranks**, matching its `.sbat`.
  Translucent geometry composites in a partition-dependent order, so it
  disables its own image gate at any other rank count, loudly. Everything else
  is bit-identical at 1 and 8 ranks.

**Runs at scale (Shaheen III, Paper 2 sweep, November 2026)**

The same few mistakes caused most of the sweep's lost days. Each rule below
is pinned by `Miniapps/gray-scott/sites/shaheen/tests/` (`test_generated_scripts.py`,
`test_build_provenance.py`) where it can be; `sites/shaheen/README.md` has the measurements.

* **Cleanup must not depend on the job finishing.** Anything that frees
  disk or files has to run when the job is killed (node failure, time
  limit, cancel), not only at its last line. Until #167 the reduction, which
  deletes the output, was submitted as the job's last step, and one node
  failure left 3 TB behind.
  Node-local `/tmp` is the exception on Shaheen: the Slurm epilog empties
  it at the end of every job, killed ones included (checked 13 Dec 2026),
  so say so beside any `/tmp` output.
* **Check who owns it before deleting it.** A delayed or repeated cleanup
  must check that what it deletes belongs to its own job (`run_job.txt`,
  `RUN_JOB_ID`) before the first `rm`, not after.
* **Know every place a backend writes.** Ascent writes its data output
  beside `data/`, not in it, and the cleanup missed about 5 TB (#162).
  When adding a backend or output, list the paths it writes and test them.
* **An empty or failed reading is unknown, not zero.** The sweep's feeder
  read a failed `lfs quota` as a full disk and stopped submitting. Retry, or
  stop with an error; never let a missing value pick a default that acts.
* **A script that uses another script's code needs a CI test, triggered by
  both.** The workstation runner for the generator's jobs copied the
  generator's sizes and options by hand, and no CI job ran it. From 11 Nov
  2026 it would have started 4096^3 jobs on the workstation, and from 15 Nov
  it stopped with an error; nobody noticed until 30 Dec. Take options and
  sizes from the other script, refuse what you do not know, run the script
  once in a test with stub programs, and list both files in the workflow's
  `paths` (`test_local_runner.py`, `test_storage_probe_job.py`). A script
  that never fails its job needs this most: when it breaks, nothing stops.
* **No status line is not success.** A killed job prints no `Run exit
  status`; count a run as done only on an explicit 0.
* **Compare like with like.** A setting that differs between the modes
  being compared (overwrite on inline but not in transit cost Catalyst +63%
  per step) is a confound. Before a sweep, diff the generated settings of
  the modes under comparison.
* **A run that dies mid-way is often the machine.** Check
  `sacctmgr show event` for the job's nodes before debugging the code; three
  failures on 24 Nov 2026 were two faulty boards just returned to service.
* **A crash confined to one node and one local rank is a hardware suspect.**
  Screen that node before touching the code: pin a test to each of the
  rank's CPUs with `taskset` and look for one CPU that fails. Test what the
  crashing code does, not just arithmetic: in Dec 2026 one faulty core
  corrupted registers on a single CPUID leaf (0x80000006, the cache-size
  query Mesa's llvmpipe runs at its first render), and integer, memory and
  AVX stress tests all passed on it. An unpinned rank landed on that core
  about half the time, which looked like a ParaView/Catalyst bug for 10
  crashes. `sites/shaheen/tools/cpuidleaf.c` checks one CPUID leaf for
  clobbered registers (`taskset -c <cpu> ./cpuidleaf 0x80000006 0 1000`; exit
  3 or a crash is a fault). Exclude the node from your jobs (`sbatch
  --exclude=<hostlist>`; the Paper 2 sweep's feeder reads its excludes from
  `feed-exclude.txt` in the sweep directory, one Slurm hostlist) and report it
  to the site.
* **Check what a build made, not what it was told to make.** A failed
  `module load PrgEnv-gnu` (it conflicts with the login node's PrgEnv-cray)
  does not stop a script: on 23 Nov 2026 CCE built the sweep's Ascent, every
  Ascent rank then held libgomp and libcraymp, and for six days inline
  volume hung and in transit renders ran 6x slower per frame, while ldd
  showed it in every run's telemetry. Build the stack only with the
  `sites/shaheen/build-*.sh` scripts: they `module swap`, check the compiler
  and every installed object, and write `build-provenance.json`. Each job
  writes `<id>_libraries.json` and warns when one process mixes OpenMP
  runtimes, MPI libraries or compilers; read that warning, and the
  generator's refusal, as a stop. Validate a new build with the run's own
  thread settings, not `OMP_NUM_THREADS=1`, which hid the contention.
* **`PMPI_Gather: Message truncated` from reader ranks, or a reader that
  hangs while writing, is often a full disk.** On 27 Nov 2026 the hero3072
  ADIOS2 data runs hit the quota in their third BP5 step; the aggregators
  threw, the reader's cleanup entered a mismatched collective, and the quota
  error was never printed. Check `lfs quota` and the run's bytes first. The
  reader now prints the write error and aborts (#199), but ADIOS2 2.9 and
  2.11 can still hang inside `EndStep` on a failed aggregator write with no
  message at all.
* **Never let Bash's `read -t` be the only thing that ends a wait.** Bash
  arms the timer and then starts the read; if the timer fires in between, the
  read never ends (shown on Bash 4.4.23 and 5.1.16, 30 Dec 2026). It is rare,
  and it looks like a hung job or a telemetry file that stops. Wait for
  something that is certain to come: the end of a process seen through a pipe
  it holds, as the two-step launch in `generate_experiments.py` does, or a
  second writer on the same pipe, as in `node_sampler.sh`. `late_read.py` in
  the Shaheen tests makes the fault happen every time. `wait -n` is no way
  out: Bash 4.4 and 5.1 miss a program that a signal ended before the call.
* **Size the quota before the run, from the generated scripts.** Output
  bytes and file counts per run are known before submission (one file per
  rank per step for Catalyst and Ascent); 2M files and 30 TiB went faster
  than expected twice. `generate_experiments.py` writes them to
  `run_sizes.tsv` and leaves out runs that cannot fit with `--quota-tib`
  (#198); a feeder reads them with `large-runs/feed_sizes.sh`, never a
  table of name patterns.

---

## Conventions

* `Testing/vignette_common.py` is imported by three different interpreters:
  pvbatch's, VisIt's CLI, and system python3. **It must never import
  `paraview` or `visit` at module level.** Tool callables are passed in as
  arguments instead.
* Every vignette writes a results JSON that the harness gates on. Add a
  measurement with `ctx.add_metric()`, an assertion with `ctx.assert_true()`,
  a CSV with `ctx.extract_path()`.
* Environment-dependent facts go in `ctx.notes`, not `ctx.add_metric()`.
  `metrics` is a correctness gate; recording how the engine was launched there
  makes every rank change look like a regression.
* **Every configuration has a complete entry in `Testing/machines.json`**
  (`Testing/machines.py`, REQUIRED). A new configuration, a new node pin or a
  move to another node kind updates its entry in its own PR, merged before
  the records that use it (records go in records-only PRs, below);
  `check_submission.py` refuses results without one, and prints a note when a
  new record's CPU count or GPU disagrees with the entry.
* **The vignette catalogue: every vignette has a complete entry in
  `vignettes.json`** (`Testing/catalogue.py`, REQUIRED): title, summary,
  level, tools and their directories, tasks, data types, scale, concepts,
  synonyms, a baseline thumbnail (or null for one that draws nothing) and a
  run command per tool and site. People's AI assistants search it today, and
  a planned "Find a vignette" page on the site will too (#171, #172). A new vignette directory
  without an entry, or an entry with a missing field, fails
  `check_submission.py`.
* **A new vignette goes into every hand-written test list.** The cluster
  suite scripts (`Testing/*_suite.sbat`), `Testing/record_local_run.sh` and
  the CI scripts (`.github/scripts/ci_paraview.sh`, `ci_visit.sh`, including
  its `prepare_machine --tests` line) each name their tests, because ex11
  runs on its own under a virtual display. A list that misses the new number
  does not fail on its own; that site just never runs it.
  `Testing/test_suite_test_lists.py` fails instead, unless the script leaves
  the vignette out on purpose through `DELIBERATELY_LEFT_OUT`, with the
  reason. Log lines say "every test but 11", never a list of numbers.
* **A new vignette is ready to merge only when** it has a ParaView and a
  VisIt version (or says why not), its catalogue entry, baselines blessed on
  KW61316, a `--no-metrics` pass on every active configuration in
  `machines.json` (a per-machine baseline only where a renderer really
  differs; the numeric gates pass unchanged everywhere) with that table in
  the PR, and at least two CodeRabbit reviews with every thread fixed or
  answered (James, 6 Dec 2026). The baseline and `--no-metrics` items are for
  the `ex` vignettes. An in situ vignette (`is`, `gs`) instead needs its own
  check passing on every site it names a run command for, with that table in
  the PR, plus the catalogue entry and the two reviews. For `gs` the check is
  `run_local.sh`, or `test_suite.py --test_type insitu`, which runs it; for
  `is` it is the CTest test, which the suite does not run.
* **Every vignette header opens with `WHAT YOU WILL LEARN`** straight after
  its title: a short list of what a reader takes away, in plain words. Why it
  is tested comes after (`WHY IT IS TESTED`). Teaching comes first; a new
  vignette without the section fails `Testing/test_vignette_headers.py`.
  Header and comment edits are not vignette changes: `code_digest` ignores
  comments and docstrings, so they never start a vignette's history again.
* Comments explain **why**, especially where the code looks wrong and is not.
  Most of this file exists because someone later will reasonably think "that
  defensive branch is pointless" and delete it.
* **Records-only pull requests.** Performance records (`*/Testing/
  performance_metrics_*.json`) go in a pull request of their own that
  changes nothing else; it needs no CodeRabbit review. Code, docs and
  baselines go in separate pull requests, under 100 files so CodeRabbit
  reviews them, with the usual two reviews (James, 8 Dec 2026).
  `check_submission.py --base` refuses a pull request that mixes them.
* No em dashes in prose.
* **No private references in this public repository.** Code, docs, records,
  commits and PR or issue text name no private KVL repositories, issue numbers
  or internal hostnames: say what changed in plain words instead ("Ibex
  ParaView 6.2.1 module rebuilt 7 Dec 2026: shared libraries, Viskores
  enabled"), so a reader of this repository can follow it (James, 8 Dec 2026).
* **Some pages here are also KSL's pages.** The KSL user docs
  (github.com/kaust-rccl/ksl-docs) include `Where_To_Visualize.md`, the
  ParaView and VisIt READMEs and `In_Situ_Vignettes/In_Situ_At_KAUST.md`
  from master at every build (`INCLUDED` in `Testing/ksl_docs_check.py`
  lists them), so an edit there is public at KSL's next rebuild. The
  ParaView README is included only down to its `ksl-docs: end` comment. Use no
  in-page (`#...`) or relative links in them: GitHub and Sphinx name heading
  anchors differently, and a relative path does not exist on the KSL page.
  Write full `https://github.com/jameskress/Visualization_Vignettes/blob/master/`
  URLs instead. `Testing/ksl_docs_check.py` renders them as ksl-docs does and
  fails CI on a link that would break (`ksl-docs-check.yml`). Run it before
  pushing an edit to one of those pages. It needs the Sphinx and MyST versions
  `ksl-docs-check.yml` installs, kept in their own virtual environment because
  docutils is pinned old. From the repository root:

  ```bash
  python3 -m venv ~/.venvs/ksl-docs
  ~/.venvs/ksl-docs/bin/python -m pip install 'sphinx==6.1.3' 'myst-nb==1.4.0' 'myst-parser==3.0.1' 'docutils==0.19'
  ~/.venvs/ksl-docs/bin/python -m unittest Testing/test_ksl_docs_check.py
  ~/.venvs/ksl-docs/bin/python Testing/ksl_docs_check.py
  ```

  A check that fails because a package is missing has not run: install the
  package, never skip the check or rely on CI to run it.
* **Tooling that has its own GitHub-hosted workflow goes into `docs_re` in
  `main.yml`.** Anything that filter does not match counts as code and runs
  the image build and suites on the shared self-hosted runner. The KSL docs
  checker did that on every push until Dec 2026.
* **Every page or chart change gets a design and language review** before it
  ships: the dashboard (`Testing/dashboard.py`, `Testing/speed_index.py`), the
  landing page and gallery (`Testing/site_pages.py`), and mock-ups. A reader
  who has not seen the code must be able to read the page. Check that:
  - every term is defined where it first appears ("typical run", "scope",
    "revision"; never an internal name like "pinned" without a gloss);
  - every ratio, percentage and colour says what it is compared against, in
    the key and in the tooltip;
  - every axis has a title with units, and its ticks say what they mean
    ("1.25x · 25% above");
  - every legend item reads on its own, without the methods section;
  - every number has a unit;
  - colours come from the one shared palette (ColorBrewer RdBu for change,
    the site slots, the version ramp), checked for colour blindness, and a
    number is printed where colour carries meaning;
  - it works in light and dark themes and at phone width, with no sideways
    scroll of the page.
  Render the page and look at it; the PR says what was checked.

---

## How work is organized

Shared with the other KVL repositories so every agent works the same way.

* **Issue first.** Every piece of work that ships as one PR has a GitHub
  issue with five sections: Problem (in James's words), Done when (what James
  will see when it works), Out of scope, Risk (what it touches that is real or
  shared, what needs James's OK), Docs (which pages change). A phase or larger
  effort gets a short parent issue with a task list of its children and a
  `phase::<n>` label.
* **Work starts on James's go.** No file changes without an issue and his go
  on it; reading to understand needs neither.
* **Status labels live on issues only**: `status::refining` (being written),
  `status::ready` (James said go), `status::in-progress`, `status::merged`
  (PR in, issue open until the result is checked), `status::deferred`
  (agreed for later). The owner closes the issue after checking the merged
  result.
* **One PR per issue, from a worktree.** Branch `<issue>-<short-name>` made
  with `git worktree add <dir> -b <branch> origin/master`; never edit the main
  checkout. The PR says "Related to #N", never "Closes", "Fixes" or
  "Resolves" (those close the issue at merge, before it is checked).
* **James merges.** `master` is protected. Say "ready to merge" only after
  the last push and a green pipeline, and push nothing after that.
* **Docs ship with the change** in the same PR. The PR template
  (`.github/pull_request_template.md`) asks which pages changed, and
  `Testing/test_docs_pins.py` fails CI when the recipes in `Testing/README.md`
  or the `MODULES.sh` defaults name a build other than `CURRENT_PINS`.
* **Answer every CodeRabbit finding.** CodeRabbit reviews every PR, stacked
  ones included (`.coderabbit.yaml`, #60). Fix each finding, or reply on its
  thread with the reason; never leave one unanswered.
* **Stay in scope.** Anything else becomes a comment or a new issue, never a
  quiet fix. Ask instead of half baking a choice.
* **Subagents** get a precise question and return facts with sources (file,
  line, time); the owning session makes the changes.
* **Shared machines.** CI runs on the self-hosted runner `z2n-fe`, which has
  no CPU cap yet; tell the KVL Coordinator session before adding CI load.
* **Self-hosted CI jobs clean up their containers.** Every job on `z2n-fe`
  shares one workspace folder, and a cancelled job's `docker run` container
  keeps running and writing into it (two master runs failed this way on
  8 Dec 2026). So every self-hosted job starts with the "Clean workspace"
  step (`CI_CLEAN_WORKSPACE`, a copy of `.github/scripts/ci_clean_workspace.sh`),
  and every `docker run` there has `--name "vv-ci-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-<job>"`
  with an `if: always()` step that removes it. `Testing/test_ci_workspace.py`
  checks all three; edit the script and the env copy together.
* **No secrets** in git, docs, commit messages or chat; print key names or
  masked values only. gitleaks looks for known patterns in staged changes
  (the pre-commit hook) and in every commit of a pull request (the Lint job).
  It is a safety net: what it does not see, such as images, PDFs, UTF-16 text,
  commit messages and pull request text, is listed in
  `.github/CONTRIBUTING.md`, and stays on you, as does chat.
  `gitleaks:allow`, `.gitleaksignore` and `.gitleaks.toml` switch it off: check
  them in review.

---

## The Gray-Scott miniapp (`Miniapps/gray-scott`)

A 3D reaction-diffusion simulation (U and V, 7-point Laplacian, periodic in
all three directions, MPI Cartesian decomposition with one halo layer)
feeding in situ and in transit backends: VTK PVTI files, Catalyst 2
(ParaView), Ascent, ADIOS2 (BP5, SST) and Kombyne-lite. The work on it is
planned in phases, each a parent issue: #11 (bootstrap), #18 (stencil
audit, sanitizers, regression tests), #28 (in situ ghosts, zero-copy,
performance logging), #38 (GPU and hybrid modes), #46 (Ascent features,
ADIOS2 in transit).

**Rules that hold now**

* **Bare metal first.** Develop and test natively on the workstation with
  the CMake presets in `Miniapps/gray-scott/CMakePresets.json` (added by #47);
  machine-local paths go in `CMakeUserPresets.json`, which #47 also adds to
  `.gitignore`. The top-level
  `Dockerfile` is a downstream distribution artifact: do not build inside it
  or change it as part of miniapp work.
* **VTK is required.** The VTK logger is used throughout. VTK and Catalyst
  must come from the same ParaView build that Catalyst loads at run time, or
  two VTKs end up in one process; the workstation uses a ParaView 6.2 source
  build (#19; recipe in #52).
* **One copy of each library per process, ADIOS2 and Viskores too.** A
  ParaView install can ship its own ADIOS2 and Viskores; Catalyst loads them.
  A gray-scott linked against a different ADIOS2 runs to the end, then
  aborts at exit with heap corruption (Shaheen's site ParaView, #182);
  CMake now refuses that (`cmake/gs_single_adios2.cmake`). Ascent
  brings its own Viskores, so Catalyst and Ascent share a binary only when
  ParaView has Viskores off. Against a ParaView with Viskores on (the
  Shaheen site module), build one binary per backend
  (`sites/shaheen/README.md`, "Vignette builds"). Check a new stack with
  `LD_DEBUG=files` on a real Catalyst run, not `ldd`: the duplicates are
  loaded at run time.
* **Backend equivalence is the headline rule.** Every backend (PVTI,
  Catalyst, Ascent, ADIOS2, Kombyne) does roughly the same thing with the
  same data, so results across them can be claimed equivalent. A change to
  one backend's mesh, ghosts or fields is a change to all of them, or a
  recorded, measured exception.
* **Measure everything.** Every code path that runs per step gets a named
  timer, and every run must write its metadata (git commit, machine,
  compiler, MPI, ranks and decomposition, grid, backend and version,
  settings) next to its numbers, so results can go straight into papers.
  Logging stays cheap, and off by default where it costs. The structured
  log that records this metadata is #26; until it merges, the log has only
  rank, host, resource usage and timer columns.

**Target invariants** (goals; each says where the code is today and which
phase makes it true; update the line when that changes)

* **Zero-copy.** Arrays handed to Conduit or VTK reuse the simulation's own
  pointer (`assert(wrapped_ptr == raw_sim_ptr)`), and nothing field-sized
  is allocated in the timestep loop. Small per-write metadata allocations
  inside the backends are accepted (James, 2026-11-08, on #25). *Today:*
  true for Ascent and Catalyst (`set_external`) and Kombyne
  (`KB_MEM_BORROW`), all on the full ghosted block (phase 3, #20 to #25;
  `docs/in-situ-backends.md`, Zero-copy). PVTI copies by design since
  #181: it writes owned cells only, gathered into buffers allocated at
  start-up. ADIOS2
  passes the simulation array to a deferred `Put()` only with
  `adios_memory_selection`; its default and span modes copy, so default
  ADIOS2 timings are not zero-copy timings.
* **Ghost cell tagging.** Halo cells are flagged (Conduit Blueprint ghost
  field, `vtkGhostType` for ParaView) so pipelines drop duplicate boundaries
  and seams disappear; each cell is owned by exactly one rank. *Today:*
  true for Ascent, Catalyst and Kombyne from one ownership rule in
  `simulation/mesh_blueprint.h`, checked by the ghost volume and render
  tests (phase 3, #20, #21, #23, #24). ADIOS2 stores each point once and
  needs no ghosts. PVTI writes each rank's owned cells under the same rule,
  pieces sharing one point plane, and no ghost flags (#181). **Ghost flags
  in a file describe the writer's decomposition**, so they are right only
  for a reader that keeps the writer's pieces whole. ParaView's parallel
  .pvti reader does not: it ignores the file's pieces and splits the whole
  extent its own way, and flagged overlap layers were dropped. Test file
  output by reading it in parallel on rank counts other than the writer's
  (`tests/pvti_parallel_read`); a serial read hides this. Kombyne exports
  (`__ghostCells`, 1 = real) and Ascent extracts (`ascent_ghosts`,
  0 = owned) keep the halo cells; readers must
  apply the mask before counting or integrating, and ParaView does not
  apply `__ghostCells` on its own. Known exceptions: a slice exactly on a
  grid plane two ranks share is cut by both, and the cutter output has no
  ghost flags, so its area doubles (Catalyst at x = 3.2 on 2 ranks); place
  slices between grid planes or deduplicate. Kombyne iso surfaces and
  slices keep faint lines at block faces (`docs/in-situ-backends.md`,
  Catalyst and Rendering).
* **Numerical equivalence.** 1 rank matches N ranks within 1e-12 relative
  (the fields themselves should match bitwise; only reductions differ by
  order). *Today:* true, noise included: the noise is a pure function of
  (seed, step, global position) (phase 2, #14, enforced by #15). Extended to
  CPU vs GPU in phase 4 (#33).
* **Four hybrid modes.** Simulation on GPU or CPU, visualization on GPU or
  CPU, with data moved only when a backend on the other side asks.
  *Today:* no GPU code. *Phase 4* (#31, #34). ParaView-Catalyst stays CPU
  only.
* **A new per-node output goes in its own subdirectory.** Readers take
  `telemetry/<job>/nodes/*.csv` as one file per node; a second CSV per
  host beside them is counted as another node (the 8 Dec 2026 cgroup
  sampler prototype, `test_cgroup_files_are_not_nodes`).
* **Count ranks from a Slurm cgroup with `task_[0-9]*`, not `task_*`.**
  Each step's `user/` tree also holds `task_special` (the step's non-task
  processes); `task_*` counts it as a rank and can take its memory peak as
  a rank's (#262 review, `test_task_special_is_not_a_task`).
* **Look at the slowest rank before comparing step times.** One rank of a
  large run can compute about 2.5 times slower for its whole life, probably
  because of an unlucky stack address, and every rank waits for it, so a
  single run's step time can double by chance. Compare the ranks' stencil
  times first, and launch timing runs with `--fixed-addresses`
  (`sites/shaheen/README.md`, "One slow rank";
  `StagedInlineAndFixedAddresses`).
* **A job's node-local `/tmp` directory is made private and checked.**
  Another job on the node may have made the path first: create it with
  `mkdir -m 700` and use or archive an existing one only if it is a
  directory, not a symlink, owned by the job user (`[ -d ] && [ ! -L ] &&
  [ -O ]`); otherwise skip that output (#262 review,
  `test_counters_dir_must_be_ours_and_not_a_link`). A directory that code is
  run from must also have no parent that others can write to, unless that one
  is sticky (`test_suite._others_can_change`, #267).
* **A timeout on one side of a coupled run must not count time spent
  waiting for the other side.** In an MPMD job the simulation and the
  reader share one MPI job: when one side exits early, the other dies in
  its next collective. The simulation's teardown guard (#75) counted its
  wait for a slow reader as a stuck teardown and killed working readers
  (#243, `common/reader_done_marker.hpp`). Any new watchdog, timeout or
  early exit in either program needs a test with a slow partner
  (`tests/teardown_guard`).

---

## Where things are

| | |
| :--- | :--- |
| `Testing/README.md` | harness reference: gates, arguments, cluster recipes |
| `Testing/LOCAL_VALIDATION.md` | what was changed and why, with measurements |
| `Testing/prepare_machine.py` | generated fixtures, `--check` as a preflight |
| `Testing/manage_metrics.py` | inspect and prune the committed history |
| `Testing/plot_metrics.py` | trend and comparison plots from that history |
| `Testing/dashboard.py` | the published results dashboard (GitHub Pages) |
| `Testing/retired_configurations.json` | configurations whose hardware left the suite: add one when a node or GPU type is dropped (and "Retired" in its `machines.json` notes), never delete its history |
| `Testing/drift.py` | drift warnings: a run far outside its own history |
| `data/make_topology_datasets.py` | ex09's four mesh topologies |
| `data/make_time_series.py` | the XML time series with real times |
| `Miniapps/gray-scott/` | the Gray-Scott miniapp; see its section above and its README |

The in situ vignettes (`In_Situ_Vignettes/`) are out of scope unless asked.
