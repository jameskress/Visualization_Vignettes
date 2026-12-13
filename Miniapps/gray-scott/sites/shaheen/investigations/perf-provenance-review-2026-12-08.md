# Paper 2: performance and provenance collection review (8 Dec 2026)

What the Paper 2 sweep records per run, what it misses, what Shaheen III lets
a user measure without root, the overhead of each candidate (A/B runs), the
collection plan for the final rerun, and the run catalog design (#257, #253,
#254, #255, #256). The literature behind it:
[perf-provenance-literature-2026-12-08.md](perf-provenance-literature-2026-12-08.md).

## 0. Proposals (short)

Every cost below is a ratio of medians: the arm's median step time divided
by the base arm's median for the same configuration and the same metric
(section 3); 1.000 is no change and above 1 is slower.

1. **Adopt the extended sampler** (per Slurm step and per rank cgroup memory
   and CPU, NIC pause and link-retry counters) on all final runs. Cost
   measured on the steps tested: none (simulation non-output step 0.999x
   base, in transit reader step 1.005x base); output steps and inline
   Catalyst were not measured with it here (#262's A/B covers inline).
2. **Adopt `perf stat` per rank** (5 hardware counters + 4 software ones) on
   all final runs, or only on a subset. Cost: none on simulation or in transit reader steps (0.997x and 1.011x base); inline Catalyst execute 1.05x base, inside the spread of the base repeats. Proposal: a separate labelled repeat, files to node-local /tmp.
3. **Darshan DXT**: subset only (one repeat per configuration) or not at all.
   Cost: in transit reader step 3.7% longer than base (median 0.767 vs 0.739 s per step), slower on all three repeats.
4. **CrayPat**: profiling study on a handful of configurations only, never
   on timed runs. Feasibility: works without relink, ~1 MB/rank, displaces Darshan.
5. **Per-run `run.json` manifest + storage probe + start-up phases**: one
   harness PR (fields only), written by the job before the run (0.9 s).
6. **Run catalog** (`run_catalog.py`, SQLite) as the way to pick runs for the
   analysis practice on the dev records, and for the final rerun: one PR
   with its tests; the sweep's registry (it names paths and nodes) stays beside
   the sweep, not in git.
7. Ask KSL for two site data sources we cannot read ourselves: Lustre
   server-side job stats (jobid_var=SLURM_JOB_ID is set, so the OSS/MDS
   have per-job I/O) and the LDMS store (ldmsd and collectl run on every
   compute node). Not taken up (0a, item 6).

## 0a. Decisions (8 Dec 2026)

1. Extended sampler on all final runs: yes.
2. `perf stat` on a separate labelled repeat (r04), files to node /tmp + tar: yes.
3. DXT only on that repeat, never on timed runs: yes.
4. CrayPat for separate profiling runs only: yes.
5. CCE-period non-Ascent runs (two OpenMP runtimes loaded): biased, as the
   registry has it. Every Paper 2 number is rerun on the final stack, so
   the dev records only need to be marked.
6. Site data (Lustre job stats, LDMS): not requested; not needed for
   Paper 2.
7. The four PRs of section 7: filed as #253-#256 under #257.

## 1. What every sweep run records today

| Source | What | Granularity | Where |
| :--- | :--- | :--- | :--- |
| Simulation timers (VTK logger) | per-rank, per-step: total, compute, halo, stencil, write, io, endstep barrier; rss_MB; alloc counters | rank x step | `perf.tar.gz`, reduced to `<id>_writer.csv` (mean/min/max/p25/p75 over ranks per step), `<id>_summary.json` (loop wall, imbalance, RSS high-water) |
| Reader timers | per-rank, per-step: ADIOS_Wait (BeginStep), EndStep, Blueprint, Vis, total; rss | rank x step | `reader_timers.tar.gz` -> `<id>_reader.csv` |
| Catalyst / Ascent internal timers | Catalyst execute phases (GS_CATALYST_TIMERS) | rank x step | `catalyst_timers.tar.gz` -> `<id>_catalyst.csv` |
| Metadata | git commit (archive), compiler, build type, MPI library, decomposition, settings, hostnames, platform (kernel, governor, boost), libraries list, start time | run | `<id>_metadata.json`, `<id>_reader_metadata.json` |
| Node sampler (1 Hz) | pm_counters node/CPU/memory power and energy, CPU temperatures, /proc/stat CPU, MemAvailable, load1, NIC tx/rx octets and 8 NACK/retry counters | node x 1 s | `telemetry/<job>/nodes.tar.gz`, summarized in `<id>_telemetry.json` |
| Slurm accounting | per step: elapsed, TotalCPU/User/System, MaxRSS, ConsumedEnergy, TRES fs/disk | step | `telemetry/<job>/sacct.txt` |
| Darshan 3.4.7 (LD_PRELOAD) | POSIX/MPI-IO/STDIO counters per file | job (per program) | `<id>_darshan/` + `.total.txt` |
| Cray MPICH NIC counters | MPICH_OFI_CXI_COUNTER_REPORT=2: min/mean/max over NICs at finalize | job | `<id>_mpich_cxi_summary.txt` |
| Environment | env (SLURM, OMP, FI, MPICH, Sst, MALLOC ...), modules, ldd of both programs, `scontrol show job`, topology, per-node platform line, one node's full platform | job | `telemetry/<job>/{env,modules,ldd,job,topology,platform*}.txt` |
| Provenance | free text | sweep | `PROVENANCE.txt`; set-aside subdirectories per run |

The regression suite (Testing/, metrics schema 8-9) records things the sweep
does not: a storage probe before each vignette (metadata, read, fsync write
latency of the data and the software tree), a PSS step peak (smaps_rollup
at up to 10 Hz), VmHWM sums, RAPL/GPU energy, `build.id` (hash of the
resolved executable). The sweep should borrow the storage probe idea and a
build id. PSS polling is too costly at 64 ranks per node; the cgroup files
below are free but measure something else: memory charged to the step,
page cache and kernel memory included, where PSS counts the pages mapped
into the processes. A run that writes cached output can show a higher
cgroup peak than PSS peak, so the two are not interchangeable.

## 2. Gaps

Known before this review, with what the tests found:

| Gap | Status on Shaheen (compute node, user) |
| :--- | :--- |
| Hardware counters (cache misses, memory bandwidth, IPC, FLOPs) | `perf stat` per process works for **user-mode core events** (perf_event_paranoid=2). System-wide (`-a`) and **uncore** (`amd_df` DRAM bandwidth, `amd_l3`) are refused; PAPI 7.2 says the same (perf_event_uncore disabled, cray_zenl3 unsupported on Genoa). Memory traffic is available only as a core-side proxy: `ls_any_fills_from_sys.dram_io_all` (L1D fills from DRAM, x64 B). FLOPs: `fp_ret_sse_avx_ops.all`. IPC: instructions/cycles. |
| Lustre client/server stats beyond Darshan | Client: `/sys/fs/lustre/llite/*/` has no `stats` (moved to debugfs, root only); no `lctl`. Server: jobstats exist (jobid_var=SLURM_JOB_ID, jobid_name=%e.%j.%u) but only KSL can read them. Darshan DXT is the user-side option. |
| Per-process memory over time | **Solved cheaply**: Slurm's cgroup v2 tree is readable per job, step and task (`/sys/fs/cgroup/system.slice/slurmstepd.scope/<job>/step_N/user/task_M/memory.{current,peak,stat}`, `cpu.stat`). Exact (kernel accounting, shared pages counted once), splits anon / file (page cache) / shmem, separates simulation, reader and sampler steps. The sampler records memory over time per step and each task's peak; a task's own `memory.current` is readable too if a rank's history is needed. |
| Network congestion / placement | Placement already recorded (topology + node lists -> corpus_index placement columns). Congestion: the NIC exposes 1890 telemetry counters; pause frames (`hni_pause_sent`, `hni_pause_xoff_sent_*`, `hni_pause_recv_*`) and link-level retry (`hni_llr_rx_replay_event`, `hni_llr_tx_discard`) are the congestion and link-health signals, now sampled. Switch-side congestion needs the fabric manager (KSL). |
| I/O wait attribution | No PSI (/proc/pressure absent), no iowait meaning for Lustre (network FS, not block). Attribution comes from our own timers (writer io/EndStep, reader ADIOS_Wait), Darshan F_READ/WRITE/META_TIME per file, and DXT per operation. |

Newly found:

1. **Darshan does not separate the two programs in MPMD runs.** In the MPMD
   layout (one MPI world, `--mpi-split-color`) Darshan writes ONE log for
   both programs, named after rank 0's executable (gray-scott): e.g.
   paper2_transit_small_N0064_catalyst_isosurface_r01 has one log with
   nprocs 4128 = 4096 simulation + 32 reader ranks. The reader's I/O is in
   it, but the `.total.txt` sums (and corpus_index's darshan_* columns) mix
   simulation and reader I/O. Split by rank (ranks >= simulation ranks are
   the reader) in the reduction. Jobs with separate sruns (the xport/steps
   layout) write one log per program and are fine.
2. **Start-up is unmeasured.** On 8 Dec 2026 a 12-node job spent ~4-5 min
   between run start and the first simulation step, and the first Catalyst
   render took 352 s (normally a few s); the sweep would record only a
   slow job. Nothing splits library loading, MPI_Init, restart read and the
   first render (restart_read_s exists; uptime in the logs is the only
   other clue).
3. **No storage or machine-health context.** The regression suite has a
   storage probe; the sweep has none, so a run during a slow /scratch or
   /sw period is indistinguishable from a slow configuration.
4. **No per-run identity of the files that ran.** ldd paths only. The 29 Nov
   Ascent/Conduit swaps kept their paths, so three libraries share one ldd
   path; which one a run used must be reconstructed from PROVENANCE.txt and
   the start time. Binary hashes exist only in some install READMEs; only
   the ADIOS2 installs have build-provenance.json (ParaView, Ascent and
   Conduit of the sweep predate build-provenance.sh).
5. **Generator version per run is not recorded** (md5s are in PROVENANCE
   prose; the job script copy is the only per-run truth).
6. **Reader CPU and memory in MPMD het steps**: sacct reports nothing for the
   `N+1` component (known since 15 Nov). The cgroup sampler covers it; in
   the separate-srun layout (current scripts) sacct does report the reader.
7. **Slurm accounting at 30 s** (SLURM_ACCTG_FREQ=task=30) makes MaxRSS of
   short steps approximate; the cgroup memory.peak is exact.
8. **Image writes are inside the in situ timer, and the catalog shows the
   cost.** The catalog's first cross-stack query compared each set-aside
   attempt of an inline Catalyst run with the run's current attempt. The
   set-aside attempt's mean step time (outputs included) ranged from 0.24x
   to 7.8x the current attempt's (136 completed pairs; software and layout
   changes contribute too). The slow ones cluster in time: the
   2 Dec 05:53-06:24 UTC reruns are all slow (paper2_strong_N1024
   catalyst_render_r01 Catalyst execute 5,486 ms per step vs 2,449 in its
   layout-B attempt; weak N0008 isosurface r03 4.1x and weak N0512 volume
   r02 2.2x its layout-B attempt). Inline `execute` includes the PNG write to /scratch, so a slow
   /scratch period reads as slow Catalyst. Needed: a separate timer for
   the image write (ParaView already logs "Save captured image" at INFO,
   reduced to `png_write` for the in transit reader; inline runs do not
   enable it yet, and Ascent is still to check), plus the storage probe of
   gap 3. Until then, compare in situ cost only between
   attempts made close together in time, and check repeats against each
   other (Hoefler & Belli).
9. **No CPU frequency over time.** pm_counters give power, not clocks;
   perf's cycles/task-clock gives each rank's effective GHz.

## 3. Candidates tested (A/B on Shaheen, 8 Dec 2026)

Set-up: two small configurations from the sweep, scripts copied unchanged
into a separate test directory (run directory relocated, executables
and checkpoints the sweep's, read only), one change per arm, arms interleaved,
3 repeats each, at most 3 jobs at once:

* T = `xport_transit_rdma_steps_f016_N0008_S004_catalyst_render` (8 + 4 nodes,
  512 simulation ranks, 32 Catalyst reader ranks, 101 steps, 6 outputs);
* I = `paper2_weak_N0008_catalyst_render` (8 nodes inline).

Arms: base (unchanged), smpx (extended sampler), perf (perf stat per rank,
`perfwrap.sh`), dxt (DXT_ENABLE_IO_TRACE=1), pat (CrayPat `pat_run`, I only,
one run). Metrics: simulation step = median over non-output steps of the mean
over ranks; reader step = median over steps >= 1 (step 0 holds start-up and
the first render); sampler CPU from sacct.

Caveat: /scratch was slow during the test (start-up 4-5 min, first render
~350 s in every arm, base included); start-up figures are noise, step times
were stable (stencil 37.6 ms).

All 18 runs exit 0 (jobs 16513233-16514195, 8 Dec 06:42-08:30 local).
Values are the medians of 3 repeats. In brackets: that median divided by
the base arm's median for the same configuration (T or I) and the same
column; 1.000 is no change, above 1 is slower (or more CPU). Sampler CPU is
the sampler step's CPU time from sacct, in CPU-seconds per job summed over
all the job's nodes. Raw data is kept on Shaheen with the A/B scripts.

| Config | Arm | Sim step ms | Sim compute ms | Slowest-rank step ms | Reader step s | Reader vis s | Sim execute ms | Sampler CPU s per job |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| T | base | 40.59 | 39.33 | 40.67 | 0.739 | 0.457 | 1.29 | 47 |
| T | smpx | 40.53 (0.999) | 39.30 (0.999) | 40.62 (0.999) | 0.743 (1.005) | 0.459 (1.004) | 1.28 (0.99) | 85 (1.81) |
| T | perf | 40.45 (0.997) | 39.35 (1.001) | 40.50 (0.996) | 0.747 (1.011) | 0.461 (1.008) | 1.30 (1.01) | 54 |
| T | dxt | 40.30 (0.993) | 39.09 (0.994) | 40.33 (0.992) | 0.767 (1.037) | 0.462 (1.010) | 1.31 (1.02) | 54 |
| I | base | 41.82 | 38.95 | 41.90 | - | - | 12,800 | 37 |
| I | perf | 41.35 (0.989) | 38.91 (0.999) | 41.45 (0.989) | - | - | 13,440 (1.05) | 39 |

Spread of the base repeats: T sim step 40.45-40.70 ms, T reader step
0.731-0.747 s, I inline Catalyst execute 11.9 / 12.8 / 17.7 s per step.

Reading:

* **Extended sampler (smpx): no measurable cost on the steps measured**
  (simulation non-output steps and in transit reader steps, configuration
  T; output steps and inline Catalyst had no sampler arm here). The
  sampler's own CPU rises from 47 CPU-s (base) to 85 CPU-s per 14-minute job
  on 12 nodes: 38 CPU-s more over 12 nodes x 840 s, about 0.4% of one core
  per node, on the core the sampler already uses.
  - Data: the per-step CSV is about 160 KB per node per 14 min; the
    per-task peaks are 64-400 KB per node.
  - Files: 3 per node instead of 1, tarred by the reduction as now.
* **perf stat per rank: no measurable cost on simulation or in transit
  reader steps.** Inline Catalyst execute is 1.05x base's median, inside base's spread
  (perf 13.3-13.9 s, base 11.9-17.7 s), so a cost of a few percent on
  threaded rendering is not excluded.
  - Data: 0.6 KB per rank, one file per rank (544 here). At 4096 nodes x
    64 ranks that is 262k files. Per-rank files on Lustre are not
    acceptable at scale: write them to node-local /tmp (tmpfs) and tar one
    archive per node, or count only 2 ranks per node.
  - What it gives, per rank:
    - IPC (simulation 2.92, reader 3.78 while polling);
    - effective user clock (1.84 GHz simulation);
    - DRAM-fill traffic (proxy; ~5 GB per simulation rank over the run);
    - FP operations;
    - L2 misses.

    No multiplexing: 5 hardware counters, all at 100%. The software events
    context-switches and cpu-migrations read 0 without kernel access, so
    drop them.
* **DXT: in transit reader step 3.7% longer than base** (median 0.767 vs
  0.739 s per step). All three repeats are slower (0.754-0.800 s vs base
  0.731-0.747 s). The Darshan log is 50% larger than base's (535 vs 354 KB)
  at 544 ranks. Not for timed runs, as NERSC also concludes.
* **Start-up and whole-run times** varied 177-1257 s in every arm, base
  included, because of the slow file system. They say nothing about
  overhead, and are themselves gap 2.
* **CrayPat pat_run** works without relinking (`srun ... pat_run $EXE_SIM`, `module load perftools`), one run on I (job 16514197, exit 0).
  - Cost: simulation step 42.05 ms, inside base's spread (41.45-42.15).
  - Data: 481 MB of profile data for 512 ranks (8 files).
  - Darshan: **no log at all**; pat_run displaced the Darshan preload.
  - Profile: the default sampling profile attributes 80% of all samples to
    `libcatalyst-paraview.so` (catalyst_execute 67%, catalyst_initialize
    13%) and does not resolve inside ParaView without more options.

  Verdict: profiling runs only, never with Darshan, never on timed runs.

## 4. Proposed collection plan for the final Paper 2 rerun

Principle: **timed runs carry only what measured as free**; everything
heavier goes on a separate, labelled repeat. Every harness change adds
fields or files only; vignette scripts and the timers stay as they are.

### On every run (r01-r03)

| Addition | Rate | Measured cost | What it closes |
| :--- | :--- | :--- | :--- |
| Extended node sampler (`node_sampler_x.sh`): per Slurm step cgroup memory.current / anon / file / shmem and cpu.stat usage; per task memory.peak; NIC `hni_pause_*`, `hni_llr_*` | 1 Hz (task peaks every 5 s) | none on the steps measured (simulation non-output, in transit reader); the sampler used 38 CPU-s more per job than base's (85 vs 47), about 0.4% of one core per node | memory over time per Slurm step (exact, so per program) and each rank's peak, not each rank's history; reader CPU and memory that sacct misses in MPMD steps; congestion and link-retry signals |
| `run.json` (`run_manifest.py`) | once, before the run | 0.9 s, measured on a login node (to measure on a compute node) | file identity (real path, inode, sha256), build provenance, generator and script hashes; the stack id |
| Storage probe (borrow `Testing/storage_probe.py`: stat/open, 4 MiB read with the page cache dropped first where `posix_fadvise` allows (else recorded as `maybe-cached`, which can read fast during a slow period), fsync write; /scratch and the software tree) | start and end of the job | ms (regression suite) | slow file system periods (8 Dec: 4-5 min start-up, 350 s first render) |
| Phase timestamps: MPI_Init done, restart read done, first step done, first output done, per program | once | nil (log lines) | start-up attribution |
| Energy at phase boundaries: pm_counters `energy`/`cpu_energy`/`memory_energy` + `freshness`/`generation` read on every node at the phase markers | at markers | nil | phase energy without integrating 1 Hz power; static vs dynamic with the idle baseline below |
| Idle baseline: 30 s of the sampler before the run starts | once | 30 s of allocation per job (3.3% of a 15 min job, 0.8% of a 60 min job) | idle vs dynamic power per node |
| MPICH CXI report level 2 with a COUNTER_FILE of the pause/LLR/NACK counters | at finalize | nil | per-job NIC summary aligned with the sampler |
| Darshan split by program in MPMD (reduction: ranks >= simulation ranks are the reader) | post | nil | gap 1 |
| Separate image-write timer: inline Catalyst gets the reader's ParaView log timers (`png_write`, rank 0 log only); Ascent only if its timings option separates the save (to check) | per output | to measure (the reader already runs with it) | gap 8 |

### On one extra labelled repeat per configuration (r04 "counters")

| Addition | Why not on r01-r03 |
| :--- | :--- |
| perf stat per rank, 5 hardware events (cycles, instructions, DRAM fills, FP ops, L2 misses), output to node-local /tmp and one tar per node | inline Catalyst cost of a few percent not excluded; 262k files at 4096 nodes if written per rank |
| Darshan DXT | in transit reader step 3.7% longer than base at 544 ranks; grows with operation count |

Cost of r04: one more run per configuration. For the list of large runs
(206 runs) that is about a third more node-hours if every configuration
gets one. Recommended instead: r04 only for the Paper 2 headline set at
each scale (strong 256/1024/2048 inline + matching in transit, about
20-30 runs).

### Profiling study, separate (never timed)

CrayPat (`pat_run` sampling) on a handful of configurations, to explain
where the time goes (Catalyst render, SST marshalling, the slow rank at
1024 nodes noted 30 Nov). Tested on 8 Dec: it works without a relink, its cost was inside base's spread on one run, it writes ~1 MB per rank, and it displaces Darshan.

### Site data (not requested, 8 Dec 2026 decision)

Not needed for Paper 2; listed for a later study.

* Lustre jobstats exports for the headline jobs (server side, keyed by
  SLURM_JOB_ID).
* LDMS / collectl data for the same jobs, and the fabric manager's
  congestion view for the window.

### Not proposed

LIKWID and uncore memory bandwidth (need root or paranoid 0); PSI (not in
the kernel); per-rank PSS polling (too costly at 64 ranks per node; the
cgroup files give a different but free figure: charged memory, page cache
included); Lustre client stats (debugfs, root only); XALT (not installed).

### Methodology (from the literature review)

* Interleave repeats over days and times; never run the repeats of one
  configuration back to back.
* Report medians with nonparametric CIs (Hoefler & Belli).
* Describe the modes on Childs' six axes.
* Break overheads down as SENSEI does.
* Keep node-hours and add node-joules (Paper 1 continuity).
* Run one square-wave pm_counters timing check on Genoa (McDaniel et al.).

## 5. Run tracking and provenance

### 5.1 The unit: an attempt

A run id (`paper2_strong_N1024_catalyst_render_r01`) is not a result: it
has been run up to six times, and each rerun moved the previous results
into a subdirectory (`layout-B/`, `old-layout/`, `pre-adios52de/`,
`adios52de-arena/`, `cce-ascent/`, `failed-preflight/` ... 27 names, ~2,100
set-asides). The catalog's row is an **attempt**: one set of results, at the
top of the run directory (current) or in a set-aside slot (superseded).
Files of a slot are named as at the top (`<slot>/<id>_metadata.json`,
`<slot>/settings.json`, `<slot>/telemetry/<job>/ldd.txt`), so the same
reader works for both (one additive `run_dir=` argument to
`corpus_index.index_run`).

### 5.2 Stack fingerprint

Per attempt, each component is resolved to a named variant:

| Component | From |
| :--- | :--- |
| gray-scott | `EXE_SIM` install directory in the job script that ran (`<id>_job.sbat`, or `generated-script-*.sbat` in a slot) |
| adios2, paraview (VTK), ascent, conduit, mpich, libfabric | the library directory ldd resolved (job's own `ldd.txt`), normalized (`lib64/../lib64`) |
| catalyst | `catalyst_lib_path` of the settings (the ParaView Catalyst dlopens, not the one linked) |
| openmp | OpenMP runtimes in ldd (`libgomp+libcraymp` = the CCE Ascent signature) |
| darshan | the LD_PRELOAD in the script |
| modules | hash of the module list |

A **registry** (JSON, private, beside the sweep) names each directory's
variant, and for a path whose target changed in place, a **timeline**
(`[{"until": "2026-11-29T06:23", "variant": "ascent-...-CCE"}, ...]`)
resolved against the attempt's start time (the simulation's
`start_time_utc`, else Slurm's StartTime). An unknown time on a timeline is
"unknown-time", never the latest variant. Anything the registry does not
know is kept as the raw path and listed in an `unregistered` table, so a new
build cannot slip in unnoticed. `stack_id` = hash of the resolved
components; `stack_name` from the registry's named stacks.

The **launch layout** is kept apart from the software (it changes timings
without changing a library): job-wide `--cpus-per-task`/`--hint`, the
simulation srun's CPUs per task, the inline Catalyst thread exports, mode
(inline/transit), sampler variant (path + timeline: forking until 30 Nov
19:00, fork-free after), any rank wrapper. `layout_id` hashes them.

### 5.3 Validity and supersession

The registry lists **issues**, each a condition over components, layout,
settings, run id, node list, node count or time, with an effect: `invalid`
(numbers must not be used), `biased` (usable with the stated correction or
only for comparisons inside the same issue), `note`. Current sweep registry:
mixed OpenMP runtimes, CCE Ascent, layout A (>=512 nodes invalid, below
biased), pre-S6 layout B, inline Catalyst on one core, forking sampler,
stock-ParaView Catalyst volume (inline >=64 nodes invalid, else biased),
ADIOS2 8d7270164 reader wait (transit), 52de5a205 arena memory, overwrite
confound, faulty-core nodes, diagnostic ADIOS2 builds, pre-#245 teardown
guard (note). Each attempt gets `issues`, `valid` (completed with an explicit
"Run exit status: 0" and no invalid issue), `superseded` (any slot) and the
registry's reason for the slot.

### 5.4 run.json (for the final rerun; harness fields only)

`run_manifest.py`, run once per job beside the ldd capture: for each program
and each library it resolves: printed path, **real path**, size, mtime,
inode, nearest `build-provenance.json` and its sha256; sha256 of the two
programs, the job script, the generator, the sampler, preloaded libraries,
the settings files (+ resolved catalyst_lib_path and staged tarball sha256);
modules; the timing-relevant env; Slurm job, nodes, QOS. `stack.id` = hash
over program hashes and (realpath, size, mtime, inode) of non-OS libraries
and of the Catalyst implementation library (`libcatalyst-<impl>.so` in
catalyst_lib_path, as `catalyst_impl`): Catalyst loads it with dlopen, so
ldd never lists it, and a replaced implementation at the same path must
still change the stack id.
The libraries are identified by metadata, not content: an overwrite in
place that keeps the real path, inode, size and mtime (possible, though
installs are not changed that way) leaves the stack id unchanged. The
programs' sha256 and each install's `build-provenance.json` sha256 cover
part of that; hashing every library's contents would close it at the cost
of reading each library once per job.
Measured: 0.9 s on a login node for both programs (134 libraries). Test:
swapping a symlinked install changes realpath and stack id while the ldd path
stays (`tests/test_run_manifest.py`). With run.json the catalog reads facts
instead of reconstructing them; the registry shrinks to names and issues.

Prerequisite for the final stack: every install has `build-provenance.json`
(the site build-*.sh scripts write it; today only the ADIOS2 installs
have one).

### 5.5 Catalog (prototype)

`run_catalog.py --registry R --db catalog.sqlite --csv catalog.csv runs/`
-> SQLite tables `attempts` (one wide row: identity, status, validity,
stack, layout, corpus_index metrics and artifact paths), `components`,
`stacks`, `issues`, `attempt_issues`, `unregistered`, `meta`. Canned queries
(`--query stacks|by-stack|valid-current|issues|unregistered|status`) and
`--sql`. Python 3.6 stdlib, runs on a login node. Tests:
`tests/test_run_catalog.py` (13).

### 5.6 Prototype run on the sweep (8 Dec 2026, catalog v2)

Built read-only from the sweep's runs directory on a login
node (~30 min on a slow /scratch; the process used 4% of one CPU, waiting on file metadata the rest of the time). The result
is **2,869 attempts: 828 current and 2,041 set aside, 33 distinct stack ids,
0 unregistered library paths.** The database is
13 MB, kept on Shaheen beside the sweep (not in git; `run_catalog.py`
rebuilds it).

Status. A run is "completed" only with an explicit "Run exit status: 0".

| | completed | failed | no status line | no output | never ran |
| :--- | ---: | ---: | ---: | ---: | ---: |
| current (828) | 606 | 15 | 7 | 3 | 197 |
| set aside (2,041) | 1,248 | 46 | 744 | 3 | - |

Stack families (named in the registry; each family has 1-6 stack ids
because the Catalyst ParaView build or a diagnostic build varies inside it):

| Family | attempts | completed | current | valid current |
| :--- | ---: | ---: | ---: | ---: |
| ADIOS2 8d7270164 + mesh-index Ascent (GNU) + gather Conduit | 637 | 625 | 182 | 182 |
| CCE-Ascent period (23-29 Nov) | 530 | 488 | 158 | 41 |
| transit, ADIOS2 52de5a205 without the arena | 229 | 215 | 215 | 215 |
| transit, ADIOS2 52de5a205 with the arena | 226 | 211 | 1 | 1 |
| ADIOS2 8d7270164 + stock Ascent (before 23 Nov) | 177 | 162 | 20 | 14 |
| ADIOS2 8d7270164 + mesh-index Ascent (GNU) + stock Conduit (29 Nov 06:23-08:52) | 101 | 99 | 1 | 1 |
| transit 52de5a205 no arena + teardown fix (-td/-td3) | 20 | 20 | 20 | 20 |
| arena-limit test (2.13.0 + #5374) | 20 | 20 | 20 | 18 |
| Greg MPI data plane test (2dc61ca) | 8 | 8 | 8 | 8 |
| no stack (never ran, failed preflight) | 921 | 6 | 203 | 0 |

Layout of the completed attempts:

| Simulation srun | Job-wide flags | Sampler | Attempts |
| :--- | :--- | :--- | ---: |
| S6 | none | fork-free | 879 |
| 3 CPUs per rank | none | forking | 624 |
| 3 CPUs per rank | `--cpus-per-task=3 --hint=nomultithread` (layout A) | forking | 349 |
| 3 CPUs per rank | none | unknown (no start time, so the sampler version cannot be dated) | 1 |
| unknown (a set-aside slot without its job script) | unknown | unknown | 1 |

The rows total the 1,854 completed attempts.

Of the 606 completed current attempts:
- **106 are invalid**: CCE-built Ascent 70, layout A 49, diagnostic build 2
  (some carry two of these);
- **500 are valid** (no invalid issue). Of these 500:
  - **172 are clean** (no issue at all);
  - **61 carry a "biased" issue** (mostly runs above 2048 nodes waiting for
    the KSL window: pre-S6, forking sampler, 8d7270164 reader wait);
  - **267 have notes only** (pre-#245 teardown guard, node later found
    faulty).

Issue counts (all attempts / current):

| Issue | Effect | All attempts | Current |
| :--- | :--- | ---: | ---: |
| sampler-forking | biased | 1,040 | 180 |
| pre-S6 | biased | 1,027 | 170 |
| ADIOS2 8d7270164 reader wait | biased | 747 | 115 |
| mixed-runtimes | biased | 530 | 158 |
| cce-ascent | invalid | 248 | 77 |
| layout A, 512+ nodes | invalid | 204 | 57 |
| inline Catalyst on 1 core | biased | 173 | 22 |
| arena memory | biased | 226 | 1 |
| stock-PV volume, inline 64+ nodes | invalid | 9 | 0 |
| diagnostic ADIOS2 | invalid | 4 | 4 |

**Cross-check:** cce-ascent matches exactly 248 attempts, the number
PROVENANCE.txt gives ("All 248 Ascent runs of 23-28 Nov are affected"),
found here independently from the start times and ldd. The 77 current
ones are all above 2048 nodes.

**mixed-runtimes** (libgomp + libcraymp) is in every process of the CCE
period, because gray-scott links Ascent even when Catalyst or ADIOS2 does
the visualization. Its effect on non-Ascent runs was never measured, so the
registry marks it "biased, untested" (decision 8). 158 current attempts
carry it, all above 2048 nodes.

Useful queries:

    run_catalog.py --db catalog.sqlite --query by-stack
    run_catalog.py --db catalog.sqlite --sql "select id, slot, stack_name, issues, writer_total_step_s from attempts where id = 'paper2_strong_N1024_catalyst_render_r01' order by start_utc"

The other canned queries are `stacks`, `issues`, `status` and
`valid-current`, one per `--query`. The `--sql` query gives every attempt of one run (`id` is the run, one
row per attempt; 6 for this one in the 8 Dec catalog) across the software
states:
the view of the development records for analysis practice and for
training data.

## 6. Files

The A/B scripts and results, the candidate tools (`node_sampler_x.sh`,
`perfwrap.sh`), the probes and the catalog with its registry are kept on
Shaheen beside the sweep, not in git.

* Code (PR #258, #253):
  - `Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/run_catalog.py`
  - `Miniapps/gray-scott/sites/shaheen/2026-WOIV-scripts/run_manifest.py`
  - `corpus_index.py` (`run_dir=`)
  - `tests/test_run_catalog.py` (13 tests) and `tests/test_run_manifest.py`
    (5 tests)
  - the whole Shaheen test suite passes

## 7. PRs (filed as #253-#256, parent #257)

1. **Catalog + manifest tools.** `run_catalog.py`, `run_manifest.py` and
   their tests, the `corpus_index` `run_dir=` argument, and docs in
   `sites/shaheen/README.md`. Changes no job.
2. **Generator, adds files only.** Each job runs `run_manifest.py`, the
   storage probe (start/end) and a 30 s idle baseline. It writes phase
   energy at the markers, uses `node_sampler_x.sh` (same main CSV columns
   plus the `.steps.csv`/`.taskpeak.csv` files), and passes a CXI counter
   file to MPICH. Optional `--counters` repeat (perf per rank to node /tmp
   + tar; DXT). The reduction splits Darshan by program in MPMD and
   summarizes the new files.
3. **Miniapp, adds log lines only.** Start-up timestamps (MPI_Init, restart
   read, writer open, first step, first output). The image-write timer
   moved to item 2 (generator): the timer exists already. Vignette scripts
   unchanged.
4. **build-provenance.json in the Spack spec.json style** for every
   install, at the final-stack rebuild.

Each needs an issue first (AGENTS.md), two CodeRabbit reviews, and a
/code-review on every push.
