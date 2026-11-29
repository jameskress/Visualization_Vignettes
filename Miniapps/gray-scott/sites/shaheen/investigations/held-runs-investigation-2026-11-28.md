# Held sweep runs: investigation, 28-29 Nov 2026

Scope: the three groups of Paper 2 sweep runs held in
`/scratch/kressjm/vv-sweep-4288f89/feed-catalyst-volume-held.txt` (the file
now has 72 lines; the task named 61). Nothing in the sweep was changed:
no vignette, Catalyst or Ascent script was edited, no held run was
released, and the feeder (`feed.sh`), `feed-list.txt`, `feed-done.txt` and
the held list were not touched. Nothing was pushed or posted.

Terms used below:

* **P**: MPI ranks taking part in the render (simulation ranks for inline
  runs, reader ranks for in transit runs).
* **IceT pass**: ParaView's `vtkIceTCompositePass::Render` for one frame,
  from the per-rank vtkLogger timers (`GS_CATALYST_TIMERS=1` with
  `PARAVIEW_LOG_RENDERING_VERBOSITY=INFO`).
* **render / composite**: IceT's own `ICET_RENDER_TIME` (this rank's local
  draw) and `ICET_COMPOSITE_TIME` (image exchange and blend).
* **residual**: IceT pass minus render minus composite, per rank. Time
  spent inside the pass doing neither.

All test jobs, with job IDs, are in
`/scratch/kressjm/vv-heldruns-test/submissions.tsv` (7 jobs, at most 2
queued at once, at most 68 nodes, 15-40 min limits, the sweep's
`feed-exclude-auto.txt` excluded). A second scheduled pass at 06:20 on
29 Nov confirmed that all 7 jobs had ended (`sacct`), that no test job
is still queued, and that the test directory holds 808 MB (scratch at
11.3 of 33 TB and 577k of 2M files). It submitted nothing new and added
only the OSPRay source check under Group 1. Job scripts and logs are kept in each
test directory. Bulk output was deleted after it was measured: 4096-file
timer directories, SST data and build objects. The PNGs stay as evidence,
2.7-4.6 MB each.

---

## Group 1: inline Catalyst volume renders far too slowly

### Diagnosis

The time goes to **ParaView's back-to-front ordering of the ranks for
ordered compositing**. That is an O(P^3) brute-force sort that every rank
runs, every frame. Volume ray casting and IceT compositing are both
cheap.

* Source: `vtkOrderedCompositingHelper::ComputeSortOrder` calls
  `vtkBlockSortHelper::Sort` (installed header
  `paraview-6.2.1-gcc13-build/install/include/paraview-6.2/vtkBlockSortHelper.h`,
  lines 277-370). The comment there reads "brute force for testing". It
  repeatedly scans the working set for a block that no other block is in
  front of, testing it against every other block, removes it, and restarts
  the scan from the beginning. That is up to P x P comparisons per pick and
  P picks, so O(P^3). It is called from `vtkIceTCompositePass::SetupContext`
  on every render, with no MPI, so every rank does the same work
  redundantly. The perspective and parallel camera paths both use it.
* The measured residual grows as P^3 and does not depend on node count or
  data size. The render and composite times stay flat:

| Test (4096^3 checkpoint, 1 frame, 2048^2) | Nodes x ranks/node | P | Render, median / max (s) | Composite, median (s) | IceT pass (s) | Residual, median (s) |
|---|---|---|---|---|---|---|
| `g1_L4096_n16_p64` (job 16297869) | 16 x 64 | 1024 | 3.61 / 4.44 | 0.84 | 4.96 | 0.50 |
| `g1_L4096_n64_p16` (job 16297830) | 64 x 16 | 1024 | 3.18 / 3.98 | 0.85 | 4.62 | 0.59 |
| `g1_L4096_n64_p64` (job 16297615) | 64 x 64 | 4096 | 3.25 / 3.49 | 0.27 | 44.97 | 41.45 |

  Going from P=1024 to P=4096 multiplies the residual by 70-83 (4^3 = 64).
  The residual's spread across all 4096 ranks is 41.42-41.46 s, so it is
  the same work everywhere rather than waiting on a straggler. P=1024 on 16
  nodes and on 64 nodes give the same residual (0.50 and 0.59 s), so node
  count and memory bandwidth do not matter.
* Extrapolating P^3 from 41.45 s at P=4096 gives ~2650 s at P=16384. The
  sweep's strong N0256 runs (P=16384) wrote one image every 2590 s and
  2478 s.
* Node telemetry of `paper2_strong_N0256_catalyst_volume_r01`
  (`telemetry/16195518/nodes.tar.gz`, <node> and <node>, 180 s bins)
  shows the same thing at scale. Each 43 min frame is about 30 min with all
  64 cores busy in user mode and **0.00 MB/s** sent on the NIC (the local
  sort), then about 10 min of mixed user/system time, then a 3 min burst of
  about 10.5 MB/s per node (the compositing). Compositing is a few minutes
  at most. The sort is most of the frame.
* For comparison, the in transit Catalyst volume readers use the same
  template, the same image size and 4096^3 data, with 128-1664 reader ranks
  of 48 threads each. They render in 2.4-10 s per frame with composite
  0.3-4 s (`*_catalyst.csv`, steps 1+). At P=1664 the sort costs about
  (1664/1024)^3 x 0.55 s, roughly 2.4 s, and that is already inside those
  in transit numbers.

### Timings from the failed sweep runs

Image times are PNG mtimes minus `PHASE run_start`. Log times are the
"Processing sim data ... output step" lines in `everything.log`.

| Run (job) | Grid | Nodes, P | Limit | Images written (s after run start) | Seconds per image | Outcome |
|---|---|---|---|---|---|---|
| weak N0008 r01 (16206210) | 1024^3 | 8, 512 | 2 h | 69, 72, 74 | 2.3-2.5 | completed, 78 s |
| weak N0008 r02 (16195515) | 1024^3 | 8, 512 | 2 h | 156, 159, 161 | 2.3-2.5 | completed, 164 s |
| weak N0064 r01 (16200876) | 2048^3 | 64, 4096 | 2 h | 242, 293, 343 | 50 | completed, 347 s |
| weak N0064 r02 (16195583) | 2048^3 | 64, 4096 | 2 h | 200, 248, 295 | 48 | completed, 299 s |
| weak N0064 r03 (16195516) | 2048^3 | 64, 4096 | 2 h | 205, 255, 305 | 50 | completed, 309 s |
| strong N0256 r01 (16195518) | 4096^3 | 256, 16384 | 2 h | 2821, 5416 | 2590 | time limit |
| strong N0256 r03 (16202341) | 4096^3 | 256, 16384 | 2 h | 4017, 6494 | 2478 | time limit |
| weak N0512 r01 (16200872) | 4096^3 | 512, 32768 | 2 h | none | > 7000 | time limit |
| weak N0512 r03 (16195517) | 4096^3 | 512, 32768 | 2 h | none | > 7000 | time limit |
| strong N1024 r03 (16195582) | 4096^3 | 1024, 65536 | 2 h | none | > 7000 | time limit |
| strong N3072 r02 (16201381) | 4096^3 | 3072, 196608 | 2 h | none | > 6600 | time limit |

The weak runs keep the data per rank fixed (128^3 cells) and still slow
down 20x from P=512 to P=4096. Strong N0256 has twice the data per rank of
weak N0512 and is faster. Both fit a cost driven by P, not by data.

Projected seconds per frame for the sort alone (P^3 from 41.45 s at
P=4096): 32768, about 21,000 s (5.9 h); 65536, about 170,000 s (47 h);
196608, about 4.6 million s (53 days).

Not tested, because the source shows they cannot help: a smaller image
(the sort works on rank bounding boxes, not pixels), a parallel camera
(it uses the same `Sort`), and OSPRay. OSPRay still draws blank volumes
here (ticket #33), and it would not avoid the sort either. Checked in the
ParaView 6.2.1 source (29 Nov, second pass): `vtkPVRenderView::GetUseOrderedCompositing`
(`Remoting/Views/vtkPVRenderView.cxx` line 2331) enables ordered
compositing whenever a representation asks for it (the volume does) and
the batch process has more than one partition. It never checks
`IsInOSPRay`. `vtkIceTCompositePass` (line 252) then calls
`ComputeSortOrder` whatever the render pass is. So Kitware's OSPRay fix on
#33 alone would leave inline volume frames just as slow.

### Options

1. **Patch `vtkBlockSortHelper::Sort` in our ParaView 6.2.1 build
   (recommended).** Our blocks are disjoint axis-aligned boxes on a regular
   grid, so a visibility order can be computed in O(P log P): sort by the
   kd/grid traversal toward the camera. A topological sort on a
   neighbour-only graph also works, as does the current algorithm without
   the restart. The O(P^2) "no restart" variant would still be about 3e8
   comparisons at P=16384 (seconds) and about 4e10 at P=196608 (minutes),
   so it is not enough for the largest runs. Cost: patch, partial rebuild
   of ParaView on a login node (an estimated 1-2 h of build time), and image
   checks at 2-3 rank counts against the current frames, which agree with
   each other at any P (README "Catalyst volume images"). Expected frame
   time at any P afterwards: render about 3-5 s plus composite about
   0.3-3 s, like the in transit readers. Needs James's approval (a build
   change) and a Kitware report, either a new ticket or a note on #33,
   with text for James to approve. All 25 held inline Catalyst volume runs
   then rerun with today's limits.
2. **Run as-is with longer limits, only where it fits.** Strong N0256
   (P=16384): about 2600 s per frame, 3 frames plus startup is about
   2.3 h. A 3 h limit, times 3 repeats, is about 2300 node-hours. Weak and
   strong N0512 and above cannot finish (5.9 h to 53 days per frame). Paper
   2 would then report inline Catalyst volume only up to 256 nodes and
   name the ParaView sort as the reason. Cheap, but it leaves a hole in the
   comparison with Ascent.
3. **Wait for Kitware.** The OSPRay fix on #33 does not address this:
   OSPRay goes through the same ordered compositing and the same sort (see
   above). It would also need a sort fix in a ParaView release, with
   unknown timing.

---

## Group 2: inline Ascent volume runs hang

### Diagnosis

The patched Ascent (`ascent-0.9.6-gcc13-meshindex-install`, used through
`install-meshindex/` since 23-24 Nov) was **compiled with CrayClang 19
(CCE) and Cray's OpenMP runtime, not GCC 13**. The mesh-index patch itself
is not the problem.

* `/scratch/kressjm/vv-ascent-index/build.log` line 1: `PrgEnv-gnu/8.6.0
  ... conflicts with the currently loaded module(s) 'PrgEnv-cray/8.6.0'`.
  `build.sh` ran `module load` instead of `module swap`, the error did not
  stop the script, and CMake picked `The CXX compiler identification is
  CrayClang 19.0.0` with `OpenMP_CXX_LIB_NAMES=craymp`.
* Result: every patched Ascent library (`libascent_mpi`, `libdray_mpi`,
  `libvtkh_*`, `librover_mpi`) needs `libcraymp.so.2`, while Viskores,
  RAJA and the rest of the stack are GCC 13 with `libgomp`. Each process
  carries two OpenMP runtimes. Every patched rank prints Cray's
  "Requested total thread count and/or thread affinity may result in
  oversubscription" warning (512 of 512 ranks in `g2_meshidx`; none with
  stock or the GNU rebuild).
* The hang is spinning, not waiting. In the sweep's weak N0008 r03 (job
  16212472), 180 of 192 cores were busy in user mode for the whole 2 h,
  with no network traffic, stuck after `Blueprint mesh verified on rank 0`
  at the first Ascent execute. `g2_meshidx` showed the same, about 142
  cores in user mode. With 3 cores per rank and both runtimes binding
  threads (`OMP_PLACES=threads OMP_PROC_BIND=spread`), the two thread pools
  contend for the same cores. The 23 Nov A/B that validated the patch
  (`vv-ascent-index/mk.sh`) ran with `OMP_NUM_THREADS=1`, which hides this.
  The in transit readers (48 cores per rank) completed with the same
  library.

### A/B (weak N0008, 1024^3 checkpoint, 512 ranks, 1 frame, sweep environment)

| Test (job) | Ascent build | Result | Run time |
|---|---|---|---|
| `g2_stock` (16297596) | stock 0.9.6, GCC 13 (`install/`, the 22 Nov binaries) | image written | 21 s |
| `g2_meshidx` (16297597) | patched, CCE + craymp (`install-meshindex/`) | no image after about 5 min, all cores spinning; cancelled | > 300 s |
| `g2_gnu_meshidx` (16297872) | patched, **rebuilt with PrgEnv-gnu / GCC 13** (test-only) | image written, **0 pixels differ from stock** | 16 s |

The 22 Nov stock sweep jobs took 0:44 to 6:25 (16139529, 16139542,
16139602, 16139609). The GNU rebuild is at
`/scratch/kressjm/vv-heldruns-test/ascent-gnu-meshindex/install`
(script `build_gnu.sh`, log `build_gnu.log`). It uses `module swap` and
stops unless `g++` is version 13. The test ran the sweep's
`install-meshindex/gray-scott` from `g2bin/bin`, picking the new libraries
up through its `$ORIGIN/../lib` rpath entry.

**Wider consequence.** Every sweep run since the switch to
`install-meshindex` that executes Ascent used the mixed-runtime build:
inline slices and renders, and in transit Ascent readers. Those runs
completed, but their Ascent timings may carry runtime contention. Catalyst
runs load the library but never call it. One data point suggests the effect
is large. The in transit 64 + 4 Ascent volume check below ran in 26 s with
the GNU build, against 48, 52 and 61 s for the same run with the CCE build
on 25 Nov (`PHASE run_start` to `run_end`). That is one run on different
nodes, not an A/B.

### Swap done (29 Nov 2026, after James chose it)

* GNU 13 build installed at
  `/scratch/kressjm/Visualization_Vignettes/software/ascent-0.9.6-gcc13-meshindex-gnu-install`
  (`/scratch/kressjm/vv-heldruns-test/build_gnu_final.sh`, log
  `build_gnu_final.log`). Its own rpath points there, not at the test
  directory, and no library needs `libcraymp`.
* In `ascent-0.9.6-gcc13-meshindex-install/`, `ascent-checkout` is now a
  symlink to the GNU build's `ascent-checkout`. The CCE build is kept as
  `ascent-checkout-cce-20261123`. `SWAP-20261129.txt` there says how to undo
  it. The sweep's binaries were not touched; `ldd` of
  `install-meshindex/gray-scott` and `analysis-reader` now resolves to the
  GNU libraries.
* Acceptance renders through the sweep's own binaries and paths:

| Check (job) | Run | Image compared with | Pixels differing (of 4,194,304) |
|---|---|---|---|
| `v1_N0008_volume` (16298318) | inline, 8 nodes, 512 ranks, 1 frame, 16 s | stock (`g2_stock`) | 0 |
| `v3_N0064_volume` (16298331) | inline, 64 nodes, 4096 ranks, 1 frame, 21 s | 22 Nov stock sweep image (weak N0064 r03) | 0 |
| `v2_transit_N0064_volume` (16298332) | in transit 64 + 4, 3 frames, 26 s | 25 Nov CCE sweep images (transit small N0064 r01) | 0, 0, 0 |

  The first `v2` submission (16298319) wrote no image: my copy script left
  out `ascent_volume.yaml`. Fixed and resubmitted. No run printed the Cray
  OpenMP warning.
* Not done: releasing the 30 held Ascent volume runs, the CCE-vs-GNU timing
  A/B, and the `build.sh` / AGENTS.md lesson. Each waits on James.

### Options

1. **Use the patched Ascent rebuilt with GNU (recommended).** Point
   `install-meshindex` at the GNU build: relink gray-scott and
   analysis-reader, or install the new libraries at the path the binaries
   already use. Then release the 30 held Ascent volume runs with their
   current limits (stock took 1-6 min). Before trusting the post-23 Nov
   Ascent numbers, A/B one inline slice config and one in transit Ascent
   config, CCE build against GNU build, 2 runs each, at 64 + 4 nodes. That
   is about 4 small jobs, under an hour. Needs James's approval (a build
   swap for the sweep). Also fix `vv-ascent-index/build.sh` and record the
   lesson ("check `ldd` for `libcraymp` and the compiler line in the build
   log") in AGENTS.md and a test, as the "Lessons into tests" rule asks.
2. **Stock Ascent for the volume runs only.** Works up to about 150k ranks
   (stock out-of-memory above that, #1825), so N3072, N3328 and N4096
   inline would still fail. Stock and patched timings are not comparable
   (step 1.30 against 0.51 s at 32k ranks), so the volume rows would differ
   in method from the slice rows.
3. **`OMP_NUM_THREADS=1` for Ascent volume runs.** It avoids the
   contention but changes the configuration being measured, and leaves the
   mixed build in place for everything else. Not recommended.

---

## Group 3: `xport_transit_mpi_steps_f128_*` hang at the first SST output

### Diagnosis

This is a scale-dependent hang specific to **the MPI data plane with the
two programs launched as separate `srun` steps**. It is not the known
#5272 problems:

* not the select() FD_SETSIZE hang: the reader uses `ControlModule=epoll`
  (printed in its parameters) and holds 128 writers per reader, far below
  1024;
* not the large-scale crash: no crash, and only 4096 writers;
* not "the MPI data plane never connects across steps" (my notes from
  11 Nov): the same launch at 8 + 4 nodes (512 writers, 16 per reader)
  completed 5 of 5 sweep runs, and the steps launch with RDMA at 64 + 4
  completed (4 of 4 checked). The MPMD launch with the MPI data plane at
  64 + 4 completed 6 of 6.

What happens, from `g3_steps_verbose` (job 16297602, a copy of
`ascent_render_r03` with reader SST `verbose=5`, 15 min):

* All 32 readers opened the stream and got step 0's metadata
  (`SstAdvanceStep returning Success on timestep 0`, 32 lines). The writers
  wrote step 65000 and then blocked at 65020 (`QueueLimit=1`, `Block`), as
  in the sweep.
* The 4 reader nodes received 32.2, 33.4, 32.1 and 31.8 GB, 129.5 GB in
  total, almost all in the first minute. Then they had 0 MB/s on the NIC
  and about 4.5 cores busy for the remaining 14 min. Step 0 holds about
  137 GB (2048^3 x 8 B x 2 fields, assuming the reader takes u and v). So
  the readers got roughly 94% of the data, and the rest never came. A
  subset of writer-to-reader transfers did not complete, and the readers
  wait for it forever.
* No Ascent image and no reader step timing were written.

Finding the exact call would need rank stacks of a stuck reader and
writer. I did not take them (not approved).

### Options

1. **Drop the 6 runs from Paper 2 (recommended).** The transport matrix
   keeps the MPI data plane with the MPMD launch at both sizes and the
   two-step launch with RDMA at both sizes. Only this one combination is
   missing, and it is not a configuration the scaling runs use (they use
   RDMA). Report it in the matrix as "hangs at 64 + 4 (128 writers per
   reader); completes at 8 + 4". Cost: none.
2. **Diagnose for an ADIOS2 report.** One more 64 + 4 test with gdb stacks
   of reader rank 0 and two writers after about 2 min, and SST verbose on a
   few writers. About 68 nodes for 15 min. Then a report to Greg on
   #5272 or a new issue, with text for James to approve. Worth it only if
   the two-step launch with MPI matters for Paper 2 or upstream goodwill.
3. **Rerun as-is with longer limits.** It does not progress after the
   first minute, so more time does not help.

---

## Recommendations

* **Group 1:** patch ParaView's `vtkBlockSortHelper::Sort` (O(P^3)
  ordering run on every rank, every frame) in our 6.2.1 build, validate
  images at 2-3 rank counts, report it to Kitware, then rerun the 25 held
  Catalyst volume runs. Without a fix, inline Catalyst volume is feasible
  only up to 256 nodes.
* **Group 2:** swap in the patched Ascent rebuilt with PrgEnv-gnu / GCC 13.
  DONE 29 Nov: swapped in, and 5 acceptance images are pixel-identical
  (inline at 512 and 4096 ranks, in transit 64 + 4). The current
  `install-meshindex` Ascent was built with CCE by accident and hangs.
  Then rerun the 30 held Ascent volume runs and A/B whether the CCE build
  skewed Ascent timings since 23 Nov.
* **Group 3:** drop the 6 MPI-data-plane two-step runs from Paper 2 and
  note the hang (128 writers per reader, about 94% of step 0 delivered) in
  the transport matrix. Optionally take stacks later for an ADIOS2 report.

The held list (72 lines) is 25 inline Catalyst volume runs, 30 inline
Ascent volume runs, 6 MPI two-step runs, plus 6 strong N3072/N3328
`ascent_data` runs and 5 transit hero runs that are in none of these
groups. I did not look at those 11.
