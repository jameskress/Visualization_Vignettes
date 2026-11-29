# Full-scale failures investigation, 29 Nov 2026

Scheduled diagnosis run (no human present). Scope: the 26-27 Nov failures held
in `/scratch/kressjm/vv-sweep-4288f89/feed-catalyst-volume-held.txt`, plus the
two 4096-node probes of 27 Nov. Nothing was changed, submitted, released,
pushed or posted. No test jobs were submitted: the logs, `sacct` and the
per-node telemetry (one memory sample per second per node) were enough to
settle all three failure groups, and none of the candidate fixes can be tried
without a build or generator change that needs James's go.

`held-runs-investigation-2026-11-28.md` does not exist in the repository, so
this report does not build on it.

Terms used below:

* **Node memory limit**: Slurm's `RealMemory=370000` MB on Shaheen III CPU
  nodes, that is 361 GiB of the 376 GiB the kernel reports (`MemTotal`).
* **Peak used (node)**: the largest `MemTotal - MemAvailable` in the job's
  per-node sampler (`telemetry/<job>/nodes.tar.gz`, about 1 s per sample).
* **MaxRSS**: Slurm's peak resident memory of the largest task in a step.
  Slurm samples it every 30 s, so a short spike just before a kill is missed.
* **Points per reader rank**: grid points held by one in transit reader rank
  (grid points / reader ranks). It sets the reader's memory.

---

## 1. Inline Ascent data, 4096^3 strong scaling, 3072 and 3328 nodes

`paper2_strong_N3072_ascent_data_r01-r03`, `paper2_strong_N3328_ascent_data_r01-r03`

### Evidence

* Every one of the six runs has an explicit Out Of Memory line. The earlier
  quick grep missed it because Slurm writes it as `Out Of Memory`, not `OOM`.
  The first `srun` error in each file is an OOM, and all other ranks are
  terminated after it:

  | Run | Job | First failed task | `Out Of Memory` line in `slurm-*.err` | gray-scott MaxRSS |
  |---|---|---|---|---|
  | N3072 r01 | 16240048 | 39106 | line 216119 | 7.18 GB (<node>) |
  | N3072 r02 | 16235065 | 191754 | line 234521 | 6.23 GB |
  | N3072 r03 | 16239791 | 189447 | line 224362 | 7.17 GB (state OUT_OF_MEMORY) |
  | N3328 r01 | 16266947 | 204485 | line 218346 | 6.42 GB |
  | N3328 r02 | 16268232 | 141313 | line 213414 | 7.05 GB |
  | N3328 r03 | 16268732 | 112324 | line 242583 | 6.91 GB |

  Each file also has `Detected 1 oom_kill event in StepId=<job>.3` lines.
* The killed ranks' stack traces (from Loguru's SIGTERM handler, about 10,000
  per run) all sit in the same place:
  `ascent::runtime::filters::RelayIOSave::execute` ->
  `conduit::relay::mpi::io::blueprint::save_mesh` -> `write_mesh` ->
  `conduit::relay::mpi::all_gather_using_schema` -> `conduit::Schema::compact_to`.
* The domain files were already written when it died: the reductions counted
  exactly one file per rank (196,608 files, 1.27 TB at 3072 nodes; 212,992
  files at 3328 nodes) and no root file. The 2048-node runs, which completed,
  wrote 393,219 files = 3 steps x 131,072 ranks + 3 root files.
* The 2048-node runs (131,072 ranks) peaked at 5.03 to 5.05 GB per rank. At
  3072 nodes (196,608 ranks) the peak is 7.18 GB. The difference is 33 KB per
  extra rank in the job.

### Diagnosis (confirmed)

Conduit 0.9.9's MPI `write_mesh` (`src/libs/relay/conduit_relay_io_blueprint.cpp`
lines 1541-1572 at tag v0.9.9) builds the root file's Blueprint index by
gathering every rank's local index to **every** rank
(`relay::mpi::all_gather_using_schema(local_bp_idx, gather_bp_idx, mpi_comm)`)
and merging them. This is the same O(ranks) all-to-all pattern our
mesh-index patch (PR #153) removed from Ascent's `Execute()`. The README
measured that gather at about 34 KB per rank in the job; the 33 KB per rank
seen here matches it. The patch did not touch this second copy, which runs
only when a relay extract (the `ascent_data` pipeline) writes.

Memory per rank needed for the gather alone, and against the node limit
(64 ranks per node, 361 GiB / 64 = 5.6 GiB per rank):

| Nodes | Ranks | Peak per rank | Fits? |
|---|---|---|---|
| 2048 | 131,072 | 5.05 GB (measured) | yes, at about 87% of the node |
| 3072 | 196,608 | 7.18 GB (measured) | no |
| 3328 | 212,992 | 7.05 GB (measured, killed before its peak) | no |
| 4096 | 262,144 | about 9.3 GB (extrapolated at 33 KB per rank) | no |

So every inline Ascent data run at 4096 nodes (strong and weak) would fail
the same way. This is Conduit's code, not ours or Ascent's; Conduit
`develop` was not checked today.

### Options

| Option | Cost | Notes |
|---|---|---|
| A. Extend our patch to Conduit's `write_mesh`: each rank uses its own `generate_index` result, which already receives `global_num_domains` (the non-MPI branch of the same function does exactly this). Rebuild Conduit into a new install dir and Ascent against it, on a login node. | About half a day: build, then a small-scale check that the root file is identical (`h5diff`) and the 2048-node peak drops, then 6 reruns (about 19,000 nodes x 10 min, roughly 3,200 node-hours) | Same reasoning as #153: every rank publishes the same mesh shape, so the union is the local index. Ascent timings change, so the three 2048-node ascent_data runs should be redone too for comparability (about 1,000 node-hours). |
| B. Drop inline Ascent data above 2048 nodes; report the limit (Conduit's root-file index is gathered to every rank) as a finding. | None | Leaves the Ascent data line of the strong-scaling plot two points short of the others, and removes ascent_data from all 4096-node runs. |
| C. Report it to Conduit and wait. | Needs James's approval for any upstream post | Does not help Paper 2's timeline on its own. |

**Recommendation: A**, with B as the fallback if James does not want another
build in the stack. The fix is small, follows a reviewed precedent (#153),
and without it 2048 nodes is the last size where Ascent data fits.

---

## 2. In transit Catalyst isosurface, hero3072 (3072 + 192 nodes, 8192^3)

`paper2_transit_hero3072_N3072_catalyst_isosurface_r01-r03`

### Evidence

* All three repeats were killed by the out-of-memory killer **on almost every
  reader node at the same moment**: 188, 187 and 185 `oom_kill` events in
  the reader step (192 reader nodes), each within about one second. It is
  not one bad node or one dense brick.
* Output step 0 completed (32.3 s in Catalyst on rank 0). Step 1 died inside
  the render: the reader logs end in `RenderView1: StillRender` ->
  `vtkIceTCompositePass: Render` after a 9.1 s contour.
* The reader node that holds the least geometry (<node>, 35 GiB of surface
  over its 8 ranks) reached 262 GiB used during step 0 and 337 GiB in step 1
  before the last sample; the busiest reader nodes reached **376 GiB, all of
  the node's memory**. Reader MaxRSS was 39.5 GB per rank (sampled every
  30 s, so below the true peak).
* Isosurface geometry (the render view's own data size, summed over ranks,
  from the Catalyst logs) is 8.2 TiB in total, a median of 5.87 GiB per
  reader rank and 46 GiB per reader node.
* The same Catalyst isosurface pipeline at 512 + 32 nodes (4096^3), which
  completes, holds 268 million points per reader rank and 4.42 GiB of
  geometry per rank, and its reader nodes already peaked at **345 GiB**
  (95% of the 361 GiB limit). hero3072 holds 358 million points per reader
  rank (8192^3 / 1536), 1.33 times as many, and 1.33 times the geometry.
* For comparison at hero3072 (all completed, peak used on the busiest node):

  | Pipeline | Reader peak MaxRSS per rank | Busiest node peak |
  |---|---|---|
  | Catalyst isosurface | 39.5 GB when killed | 376 GiB (killed) |
  | Ascent isosurface | 42.7 GB | 310 GiB |
  | Catalyst volume | 15.9 GB | 138 GiB |
  | Catalyst slices (render) | 14.9 GB | 130 GiB |
  | Ascent slices / volume | 18.8 / 17.2 GB | not sampled here |

### Diagnosis (confirmed: reader nodes ran out of memory)

The Catalyst isosurface needs more memory per point than Ascent's: the
README already notes that VTK hands OSPRay a copy of the mesh every frame
and Embree builds a BVH over it. At 268 million points per reader rank that
already fills 95% of a node; at 358 million it needs about 1.33 x 345 =
460 GiB, which no Shaheen III node has. Step 1 needs more than step 0 (about
75 GiB more on the lightest node), most likely because the previous frame's
geometry or OSPRay copy is still held while the new one is built, and
because the reader's allocator setting (`MALLOC_MMAP_MAX_=0`, huge
`MALLOC_TRIM_THRESHOLD_`) keeps freed memory in the heap. That part is a
hypothesis; the out-of-memory itself is not. Node-local Catalyst staging is
not the cause (a 0.9 GB copy).

Side finding to check: the kernel command line of these nodes says
`DISKLESS_WRITABLE_TYPE=tmpfs-overlay`, so the README's statement that
`/tmp` on compute nodes is "local disk, not tmpfs" may be wrong. If `/tmp`
is in memory, Catalyst staging costs about 1 to 2 GB of RAM per reader node.
That is too small to matter here, but the README sentence should be
verified (`df -T /tmp` in a job).

### Options

| Option | Cost | Notes |
|---|---|---|
| A. Drop the Catalyst isosurface at hero3072 from Paper 2 and report why (it needs about 1.3 times a node's memory at 16:1 fan-in in nodes; Ascent's isosurface fits). | None | A real result: at this load per reader, only Ascent's isosurface fits. |
| B. Rerun with 384 reader nodes (3072 + 384 = 3456 nodes, inside the 3500-node standing OK), 179 million points per reader rank. | Generator config change; about 3 x 3456 nodes x 12 min, roughly 2,100 node-hours | Different fan-in from every other hero3072 run, so it compares only with itself. |
| C. Fewer reader ranks per node, or the default allocator for this run only. | Small, but uncertain | Neither reduces the data on a node; the allocator setting was worth about 10% of peak at 64 + 4, not the 25% needed. It is also a confound. Not recommended. |

**Recommendation: A.** Also treat the 4096 + 256 hero Catalyst isosurface
(268 million points per reader rank, the same load as 512 + 32) as at risk:
it should fit, but with about 5% headroom.

---

## 3. In transit ADIOS2 data, hero3072 (3072 + 192 nodes, 8192^3)

`paper2_transit_hero3072_N3072_adios_data_r01` (job 16269728), `_r03` (job 16269850)

### Evidence

* r01: 88 reader ranks abort with `Fatal error in PMPI_Gather: Message
  truncated` (`MPI_Gather(scount=1, MPI_UNSIGNED_LONG, rbuf=(nil), root=0)`)
  at 13:13:54-57, 522 s after `run_start`. The 88 ranks are reader ranks
  8, 16, 24, ... (world rank 196,608 + 8k), that is, the first rank of each
  reader node, which are the BP5 aggregators (`NumAggregators=192` for 1536
  writer ranks). The truncation messages show the other ranks of the same
  communicator in a different, larger gather (144 bytes per rank against 8):
  the ranks are not in the same collective.
* r03: no MPI error at all; the job ends after 9 min 26 s (batch exit 143,
  not the time limit).
* **Both wrote 21.85 TB (19.9 TiB) before they stopped**: 195 files each
  (192 BP5 subfiles + metadata), r01 21,850,820,219,655 bytes and r03
  21,858,030,285,575 bytes, per their reductions. The simulation had already
  sent all three steps and was waiting in `Close`.
* Space: three 8192^3 steps of `u` and `v` are 3 x 8.0 TiB = 24 TiB. At the
  start, the pre-flight check reported 21,006 GB free (r01) and 21,002 GB
  (r03). The user quota is 31.0 TiB. 19.9 TiB written is exactly where the
  quota runs out on top of what was already stored.
* The feeder reserves a flat 20 TiB for any hero data run
  (`need_of` in `feed.sh`: `*hero*_data_r*) echo 20`), so it let a 24 TiB
  run start with about 20 TiB free. The README's reader-overwrite option,
  which keeps hero Catalyst and Ascent data runs small, explicitly does not
  apply to ADIOS2 data runs.
* The 8192^3 checkpoint alone is 8.1 TiB and the 4096^3 one 1.1 TiB. Even on
  an otherwise empty scratch, 31.0 - 9.2 = 21.8 TiB is the most a run can
  write, which is less than 24 TiB.
* The 22-23 Nov attempts (16139544, 16151989, 16158022) also failed; one was
  already filed as `failed-diskfull` (12.6 TB free at its start).

### Diagnosis (confirmed: quota exhausted; the MPI error is the symptom)

The reader ran out of quota partway through its third BP5 step. In ADIOS2's
TwoLevelShm aggregation an aggregator that fails a write captures the
exception, drains its node's shared-memory chain and rethrows; the code's own
comments expect the job to be killed by an `MPI_Abort` at "the next MPI
collective". In our reader, the exception unwinds `backend->Run()`, and the
`AdiosWriterBackend` destructor calls `m_writer.Close()`, a collective, on the
aggregator ranks only, before the `catch` in `main.cpp` can print the error
and call `MPI_Abort`. The aggregators therefore enter `Close`'s gather while
the other ranks are still in the step's metadata gather, and MPICH aborts on
the mismatch. That is why no quota or `errno` message appears. In r03 the
same mismatch apparently hung instead of aborting.

So it is ours, not an ADIOS2 bug: the run cannot fit in the quota, and our
reader's cleanup hides the real error. No ADIOS2 issue should be filed for
this, and it is unrelated to #5272.

### Options

| Option | Cost | Notes |
|---|---|---|
| A. Run hero ADIOS2 data with 2 output steps (16 TiB) instead of 3, and set the feeder's reservation for it to 17 TiB or more. | Generator option for these runs only; 2 runs x 3264 nodes x 10 min | The usual metric (median of output steps 1 and later) then rests on one step per run. It differs from every other run's 3 outputs. |
| B. Ask KSL for a temporary quota increase (about 40 TiB for a day) and run the 3 repeats one at a time with the reservation set to 25 TiB. | One KSL request (James), 3 runs | Keeps the configuration identical to the others. |
| C. Add per-step file replacement to the `adios_writer` backend (a new BP5 file per step, the previous one deleted), like the Catalyst/Ascent overwrite option. | Reader and generator code change, A/B test | Changes what is measured, as overwrite did for Catalyst (+63%). |
| D. Drop the hero ADIOS2 data point; keep in transit ADIOS2 data at 64 + 4 and 512 nodes. | None | |

**Recommendation: D for Paper 2, unless the paper needs an 8192^3 in transit
data-write point, in which case B.** The same applies to the 4096 + 256
hero and all three 8192^3 staging-sweep ADIOS2 data runs (each 24 TiB).

Independently, two cheap fixes would have saved a day here (both need an
issue and James's go):

* `feed.sh`: size each data run from its grid and output steps instead of a
  flat 20 TiB, and refuse a run that cannot fit the quota at all. That is the
  AGENTS.md rule "Size the quota before the run, from the generated scripts".
* `analysis/main.cpp` / `adios_writer_backend.cpp`: print the exception and
  call `MPI_Abort` before the backend is destroyed (or skip `Close()` while
  unwinding), so a write error reports its cause instead of an MPI collective
  mismatch. Worth a line in AGENTS.md too: "a full quota in a BP5 write shows
  up as `PMPI_Gather: Message truncated`".

---

## 4. Full-machine probes (submitted 27 Nov 18:20, `--qos=ex`, 1 h limit)

### `paper2_strong_N4096_catalyst_render_r01` (job 16276911, 4096 nodes): ran, clean

* Queued 3 h, ran 21:22 to 21:45, **23 min 28 s**, exit 0, all three images
  written (`catalyst_render_130000/130020/130040.png`, 2.1 MB each). The
  images were not compared with the 3328-node frames; they should be looked
  at before the result is used.
* Timings against the same pipeline at smaller sizes (seconds; each output
  step's `execute` is the mean over ranks):

  | Nodes | Catalyst start-up (`create_writer`) | Output step 0 | Output step 1 | Output step 2 | Restart read |
  |---|---|---|---|---|---|
  | 1024 | 136-148 | | | | 11-182 |
  | 2048 | 296-308 | | | | 12-15 |
  | 3072 | 447-456 | | | | 20-23 |
  | 3328 (r01) | 480 | 332.3 | 2.03 | 1.95 | 23 |
  | 4096 | 586 | 163.3 | 2.08 | 2.03 | 21 |

  The rendered steps take the same time at 4096 as at 3328 nodes (about
  2.0 s): inline Catalyst slices stop scaling past 3328 nodes. Catalyst
  start-up plus the first step (Python and ParaView imports from Lustre on
  262,144 ranks) is 750 s at 4096 nodes against 812 s at 3328 and
  dominates the job: about 12.5 of its 23.5 minutes. The first step was
  faster at 4096 than at 3328 nodes; this was not investigated.

### `paper2_transit_sweep_64_N4096_S064_ascent_render_r01` (job 16276912, 4160 nodes): ran, out of memory

* Queued 12 h, ran 06:25 to 06:32 on 28 Nov, **7 min 25 s**, exit 1. All 64
  reader nodes had an `oom_kill` event (64 events); reader MaxRSS 46.0 GB
  per rank. The simulation had sent all three outputs. No reader step
  completed, so there are no per-step reader timings, and the perf
  reduction failed (`perf/` kept, 2623 of 4096 timer files).
* Expected from the load: 8192^3 over 512 reader ranks is 1.07 billion
  points per rank, 3 times hero3072's, where Ascent slices already used
  18.8 GB per rank.

### Recommendation on the remaining 4096-node runs

There are 168 generated scripts with `N4096` (the brief said 165): strong
(4096^3 inline) and weak (8192^3 inline), 10 pipelines each, hero
(4096 + 256), and the staging sweep with 64, 128 and 384 reader nodes
(8192^3), 9 pipelines each, all times 3 repeats. They also need a
coordinated KSL window: KSL's limit is 2048 nodes per user, and `ex` only in
agreed windows.

Points per reader rank, against what is known to fit:

| Set | Points per reader rank | Verdict |
|---|---|---|
| sweep S064 (4160 nodes) | 1.07 billion | **Exclude all 27.** Rendering ran out of memory; volume and isosurface need more; ADIOS2 data needs 24 TiB. |
| sweep S128 (4224 nodes) | 537 million | Render and volume probably fit (about 22 to 28 GB per rank, scaled from hero3072). **Exclude isosurface** (Ascent's alone would need about 64 GB per rank) and **ADIOS2 data** (quota). Catalyst and Ascent data are untested at this load. |
| sweep S384 (4480 nodes) | 179 million | Memory fine for every pipeline. **Exclude ADIOS2 data** (quota). The largest jobs (4480 nodes). |
| hero (4352 nodes) | 268 million | Same load as 512 + 32. **Exclude ADIOS2 data** (quota). Catalyst isosurface at risk (about 5% headroom). |
| strong (4096 nodes, 4096^3) | inline | Catalyst render works (probe). **Exclude Ascent data** unless the Conduit fix (section 1, option A) is built. |
| weak (4096 nodes, 8192^3) | inline | **Exclude Ascent data** (same 262,144-rank gather). Inline ADIOS2 data writes 3 x 8 TiB = 24 TiB too: **exclude** (quota). Inline Catalyst data writes one file per rank per step (786,432 files) and about 24 TiB: check before running. |

**Recommendation:** do not run the 4096-node set as one batch. If James and
KSL agree a window, the runs worth it are strong (minus Ascent data), weak
render, volume and isosurface (Catalyst and Ascent), hero render, volume and
isosurface, and S384 and S128 render and volume. Without ADIOS2 and Ascent
data, S064, and S128 isosurface, that is about 30 configurations (strong 9, weak 7 with baseline, hero 6, S384 4, S128 4), or about 90 runs
at roughly 4100 to 4500 nodes for 10 to 25 min each. The strong-scaling
probe suggests that inline Catalyst gains nothing per step past 3328 nodes,
so one repeat per configuration at 4096 may be enough for the paper's
scaling story. Use three repeats only where the 4096 point is a headline
number (hero).

---

## Things not done or not checked

* No reproduction jobs were submitted (see top); nothing was written to
  `/scratch/kressjm/vv-fullscale-test`.
* Conduit `develop` was not checked for the `write_mesh` gather.
* The 4096-node Catalyst images were not compared with 3328-node frames.
* What sent SIGTERM to r03 of the ADIOS2 data run (batch exit 143) is not
  recorded anywhere I found.
* `paper2_strong_N3072_adios_data` has one repeat with exit 0, one with 143
  and one without a status line; that is outside this brief and was not
  examined.
* The held list, feeder, `feed-list.txt` and `feed-done.txt` were not
  touched.
