# ParaView ordered-compositing sort: patch and verification, 29 Nov 2026

Follows Group 1 of `held-runs-investigation-2026-11-28.md` (inline Catalyst
volume renders take ~40 min per image at 256 nodes). James's decision: "Do
this just for our runs and verify that this is an issue. Then we can report
to Kitware and fix in main Shaheen and Ibex when new ParaView is released."

Nothing in the sweep was changed: no generator, script, binary, feeder or
list was touched, and none of the 25 held runs was rerun. Nothing was posted
or sent.

Terms (as in the investigation):

* **P**: MPI ranks taking part in the render (one block per rank).
* **IceT pass**: `vtkIceTCompositePass::Render` for one frame, per rank, from
  the vtkLogger timers (`GS_CATALYST_TIMERS=1`,
  `PARAVIEW_LOG_RENDERING_VERBOSITY=INFO`).
* **render / composite**: IceT's `ICET_RENDER_TIME` and `ICET_COMPOSITE_TIME`.
* **residual**: IceT pass minus render minus composite, per rank.
* **stock**: the sweep's build, `software/paraview-6.2.1-gcc13-build`.
* **patched**: the new build, `software/paraview-6.2.1-gcc13-blocksort-build`.

## Summary

* **Confirmed as the cause.** At 4096 ranks the stock build spends 50.5 s
  per frame in the ordered-compositing sort (IceT residual) and the patched
  build 0.08 s. Running both algorithms side by side in the patched binary
  (`VTK_BLOCKSORT_VERIFY=1`) times the stock sort at 41.7-52.7 s on every
  rank, against 0.004 s for the new one. At 1024 ranks the figures are 0.39 s
  and 0.06 s. At 16,384 ranks (256 nodes) the patched frame's whole IceT
  pass is 2.85 s (residual 0.13 s). The sweep's stock runs at that size took
  about 2,500 s per image.
* **Same pictures.** The patched build writes PNGs that are byte for byte
  the same as stock (same md5) at 1024 and 4096 ranks, and at 16,384 ranks
  they match the sweep's own stock frames. All 10,240 sort calls
  checked in place gave exactly the same rank order as stock.
* **Upstream has not fixed it.** `vtkBlockSortHelper.h` is unchanged in VTK
  master (28 Nov 2026) since a lint change in January 2025, and the brute
  force loop dates from 2020. ParaView master has not touched
  `vtkOrderedCompositingHelper.cxx` since 2023. No open issue or merge
  request mentions it.
* **Patch:** a new `Sort` that returns the same order in O(P log P). It is
  one header, with no ABI change. A patched ParaView 6.2.1 is built in a new
  directory. The sweep is unchanged.

## Upstream status (read-only check, 29 Nov 2026)

* VTK: `Rendering/Volume/vtkBlockSortHelper.h` at master `d08be5b9d6`
  (VTK Nightly Date Stamp, 2026-11-28) has the same md5 as the copy in the
  ParaView 6.2.1 tarball (`b8d04846fecd8b1516fef730fa09b43a`). History of
  the file:
  * `876f9aeb07` (2020-02-25, Ken Martin, "Fix sorting of blocks in
    vtkMultiBlockVolumeMapper") introduced the current `Sort`, with the
    "brute force for testing" comment;
  * `42c0d5c9f7` (2023-08-26, "Attempt to handle disconnected blocks") was
    reverted by `f9c0cd371f` (2024-02-26, MR !10917);
  * the remaining commits through `58ba929f70` (2025-01-26) are lint and
    deprecation changes only.
* ParaView: `Remoting/Views/vtkOrderedCompositingHelper.cxx` last changed in
  `128b1a81a6` (2023-07-28, SPDX headers). It still calls
  `vtkBlockSortHelper::Sort` from both `ComputeSortOrder*` paths, at master
  `2756fc49e2` (2026-11-28).
* Kitware GitLab search (VTK and ParaView issues and MRs, "BlockSortHelper",
  "ordered compositing") returned only MR !10917 above and closed VTK issue
  #19048 ("vtkBlockSortHelper needs more documentation"). There was nothing
  to backport, so I wrote a new implementation.

## Why the stock sort is O(P^3)

`Sort` keeps a working list. It scans the list for the first block that no
other block is in front of, testing that block against every other block,
moves it to the result, and **restarts the scan from the beginning**. In
the worst case that is P picks x P candidates x P comparisons. The order it
produces is well defined: the lexicographically smallest topological order
(by input position, which is the rank) of the "is in front of" relation,
reversed. How long it takes depends on the camera, because the restart is
cheap when the lowest-numbered free block is near the front of the list.
In the standalone test, a 1024-block grid took 0.003 s to 1.2 s depending on
the view. The sweep's camera is close to the worst case. ParaView calls it
twice per frame on every rank (2048 calls for 1024 ranks in one frame). One
call is cheap and the other is the 41-53 s one at P=4096.

## The patch

`paraview-6.2.1-blocksort.patch` (one file,
`VTK/Rendering/Volume/vtkBlockSortHelper.h`, +351/-1, sha256
`31c26196258d2f8533a4a7920f5352d5a541605878ae6b0c8292739f2ba8b911`):

> Since #203 this v1 patch is `patches/paraview-6.2.1-blocksort-v1.patch`;
> `patches/paraview-6.2.1-blocksort.patch` now holds the reviewed v2 (see
> `../README.md`, "ParaView"). The sweep's install was built from v1.
> The O(P log P + K) cost below counts only the pairs kept. The work is
> the pairs visited in the grid, rejected ones included, and it can reach
> O(P^2) for very uneven layouts. The times below were measured on brick
> decompositions and are not a bound for every layout.

* The original function is kept verbatim as `SortBruteForce`.
* The new `Sort` returns **the same order** (and the same output when the
  relation has a cycle):
  1. It reads all P bounding boxes once.
  2. It finds candidate pairs with a uniform grid
     (`detail::FindCandidatePairs`). `CompareBoundsOrderWithUncertainty`
     can be non-zero only for boxes that overlap with positive length on two
     axes and are at most 0.0205 x (sum of half diagonals) apart on the
     third. Padding every box by 0.025 x its half diagonal therefore turns
     every such pair into an intersecting pair. Boxes that are invalid,
     non-finite or very large are paired with all others, and if the grid
     cannot be sized it falls back to one cell. The candidate set is
     therefore always a superset, so the result stays exact.
  3. It evaluates the unchanged comparison on candidate pairs only, in both
     directions.
  4. Kahn's algorithm with a min-heap on input position gives the same
     lexicographically smallest order as the restart loop.

  Cost: O(P log P + K), with K about 10P for a 3D brick decomposition (10,620
  candidate pairs at P=1024, 46,620 at P=4096).
* Runtime switches, for testing only: `VTK_BLOCKSORT_BRUTE_FORCE=1` selects
  the stock algorithm, and `VTK_BLOCKSORT_VERIFY=1` runs both and prints one
  line per call (block count, candidate pairs, "orders identical" or
  "DIFFER", both times). A Kitware version would drop these.
* The callers (ParaView `vtkOrderedCompositingHelper`, VTK
  `vtkMultiBlockVolumeMapper`, `vtkMultiBlockUnstructuredGridVolumeMapper`,
  `vtkVolumeTexture`) are unchanged. Only RemotingViews and
  RenderingVolumeOpenGL2 pick up the header.

Standalone check, before building ParaView
(`/scratch/kressjm/vv-pv-blocksort/unittest/`, compiled against the
sweep's installed 6.2.1 headers, run on a login node): **391 of 391** inputs gave
an identical order. The inputs were regular grids of 512-2048 blocks
(touching, and with 1 or 2 overlapping ghost layers), shuffled rank order,
cameras inside, outside and parallel, random overlapping and invalid boxes
(cycles: both report "sorting failed" and write identical output), and
balanced and degenerate kd partitions. Time per call for a regular grid:

| P | stock (`SortBruteForce`) | patched |
|---|---|---|
| 1024 | 0.96 s | 0.0008 s |
| 4096 | 32.4 s | 0.0037 s |
| 16384 | not run | 0.016 s |
| 65536 | not run | 0.066 s |
| 196608 | not run | 0.19 s |
| 262144 | not run | 0.25 s |

## The patched build

* Source: the same `ParaView-v6.2.1.tar.xz` the sweep build used (md5
  `03e506bfae393c0f0c9b7692d99aa81b`, checked), extracted and patched by
  `apply-paraview-blocksort-patch.sh` into
  `software/paraview-6.2.1-blocksort-src/` (the patch and the apply script
  are copied there, with `PATCH_PROVENANCE.txt`).
* Build: `software/build-paraview-6.2.1-gcc13-blocksort.sh` is a copy of
  `build-paraview-6.2.1-gcc13.sh` with the same modules (PrgEnv-gnu 8.6.0,
  gcc-native 13.2 / g++ 13.3.1, cmake 3.28.3, cray-mpich 8.1.32,
  `CRAYPE_LINK_TYPE=dynamic`) and the same options. Only three things
  differ: the build directory, `paraview_SOURCE_SELECTION=source` with
  `paraview_SOURCE_DIR` set to the patched tree (the superbuild applies no
  patches of its own to 6.2.1), and a copy of the original `downloads/` so
  nothing was fetched. It was a full superbuild on a login node, 03:51-05:04 UTC
  (73 min). Then `strip-paraview-6.2.1-gcc13-blocksort.sh`, a copy of the
  sweep's strip script with only the path changed, split out debug info as
  for the sweep build.
* Install: `software/paraview-6.2.1-gcc13-blocksort-build/install`
  (Catalyst at `install/lib/catalyst`). Provenance is in
  `install/BLOCKSORT_PROVENANCE.txt`: host, date, build script hash,
  superbuild commit `a173d600`, tarball md5, patch and header hashes,
  compiler, cmake and module list. The patch is copied there too. The build
  intermediates were deleted afterwards, as for the sweep build (12 GB and
  26k files remain).
* Gray-Scott: the sweep's `install-meshindex/gray-scott` has the stock
  ParaView lib in its DT_RPATH, which overrides `LD_LIBRARY_PATH`. With the
  stock binary, VTK Common would load from the stock install and
  RemotingViews from the patched one. The tests therefore use a copy,
  `/scratch/kressjm/vv-pv-blocksort/bin/gray-scott`, whose RPATH was changed
  with `chrpath`: ParaView lib to the patched install, and the empty
  `$ORIGIN/../lib` dropped. Nothing else changed (`bin/README.txt` has both
  hashes). Each job logs where `libvtkCommonCore` and
  `libvtkRemotingViews*` resolve, and every variant resolved entirely to
  its own install.

## Verification on Shaheen (4096^3 checkpoint, 1 frame, 2048^2)

Same test as the investigation: the 4096^3 restart, one step, one image,
and the sweep's environment copied from `g1_L4096_n64_p64`. Each job ran
stock, patched and verify one after another **in one allocation**, so all
three used the same nodes. Jobs are listed in
`/scratch/kressjm/vv-pv-blocksort/submissions.tsv`, which also records the
excluded nodes, the node counts (at most 256 at once), and that no more than
2 jobs were queued at a time. Catalyst node-local staging was off
(`catalyst_stage.enabled=false`), so nothing went into the compute nodes'
/tmp. That /tmp is memory-backed tmpfs, not local disk (coordinator, 29
Nov), and no memory numbers are reported here.

| Test (job) | Nodes x ranks/node, P | Variant | Render, median (s) | Composite, median (s) | IceT pass, median (s) | Residual, median [min-max] (s) | Catalyst execute (s) |
|---|---|---|---|---|---|---|---|
| p1024_n16 (16300479) | 16 x 64, 1024 | stock | 3.72 | 0.17 | 4.28 | 0.390 [0.386-0.396] | 28.7 |
| | | patched | 2.88 | 0.86 | 3.80 | 0.058 [0.050-0.086] | 28.2 |
| | | verify | 3.53 | 0.16 | 4.18 | 0.478 | 21.1 |
| p4096_n64 (16300480) | 64 x 64, 4096 | stock | 3.86 | 0.25 | 54.60 | **50.49** [50.45-50.65] | 79.8 |
| | | patched | 2.19 | 0.07 | 2.34 | **0.078** [0.062-0.165] | 19.6 |
| | | verify | 0.72 | 0.50 | 54.07 | 52.85 | 56.7 |
| p16384_n256 (16300588) | 256 x 64, 16384 | patched | 2.43 | 0.29 | 2.85 | **0.127** [0.092-0.134] | 26.7 |
| sweep strong N0256 r01/r03 (16195518, 16202341) | 256 x 64, 16384 | stock | | | | | about 2,500-2,600 s per image (PNG times) |

"Catalyst execute" is the miniapp's `execute` timer for the step (mean over
ranks). It includes Catalyst's first-call pipeline setup and the PNG write,
which is why it is about 20 s even when the frame itself is fast. The
render/composite split moves between runs (IceT measures each rank's wait
in different places), but render plus composite stays at 2-4 s throughout.

**In-place check (verify).** Every call compared the order from the new
sort with the stock sort's order on the same boxes and camera:

| P | Calls | Orders identical | Stock sort per call (s) | New sort per call (s) |
|---|---|---|---|---|
| 1024 | 2048 | 2048 | median 0.00002, max 0.45 | mean 0.0005, max 0.0013 |
| 4096 | 8192 | 8192 | median 0.00002, slow call 41.7-52.7 | mean 0.0019, max 0.0044 |

The verify run's residual (52.85 s at P=4096) is that stock sort running
inside the same pass, so it reproduces the stock run's 50.5 s from inside
the patched binary.

**Scaling.** The residual went from 0.39 s at P=1024 to 50.5 s at P=4096, a
factor of 129 for 4x the ranks (P^3 predicts 64). The 28 Nov runs gave
0.50 s and 41.45 s on other nodes. The patched residual is flat at
0.06-0.08 s.

**P=16384.** Only the patched build was run here, because a stock frame at
this scale costs about 45 min of 256 nodes. The stock numbers come from the
sweep's own runs, and the investigation's P^3 extrapolation (about 2,650 s)
matches them. Patched: residual 0.13 s, whole IceT pass 2.85 s, and the job
was 115 s from start to end, including startup.

**Images.** Pixel comparison (`imgdiff.py`, RGBA, every pixel), and md5:

| P | stock vs patched | stock vs verify | md5 (all three) |
|---|---|---|---|
| 1024 | 0 of 4,194,304 pixels differ | 0 differ | `deff790cd2543926217e18cca256b1ee` |
| 4096 | 0 of 4,194,304 pixels differ | 0 differ | `8742405ee059cece469729e07a51ab61` |
| 16384 | 0 differ against the sweep's stock `paper2_strong_N0256_catalyst_volume_r01` **and** `_r03` frame 130000 (same checkpoint, same script md5) | (not run) | `0d558bab3daeeb0779eaa987d0233eb7` |

The P=4096 stock image is also identical, pixel for pixel, to the 28 Nov
investigation image (`vv-heldruns-test/g1_L4096_n64_p64`). As expected, the
same frame at P=1024 and P=4096 differs by up to 11 levels on 13.9% of
pixels: the blend order of partition boundaries changes with P (README
"Catalyst volume images"). That is not a patch effect. Because the order is
identical, the patch cannot change any image.

**Clean-up.** I deleted the per-rank timer and perf directories, the
duplicate PNGs and a pristine source extract after measuring. What remains
is in `/scratch/kressjm/vv-pv-blocksort` (70 MB, 86 files): one stock PNG
each at P=1024 and P=4096, `images_md5.txt` (md5 of every image before
deletion), per-rank `icet_per_rank.txt`, `run.out`/`run.err` (with all
verify lines), `summary_ab.txt`, `summary_p16384.txt`, the job scripts,
`mkab.sh`, `summarize.sh`, `imgdiff.py` and `unittest/`. No test job is
still queued.

## What switching the sweep to the patched build would take

Not done; for James to decide.

1. Point the generator's ParaView path at
   `paraview-6.2.1-gcc13-blocksort-build/install`. That covers
   `CATALYST_LIB_DIR`, `LD_LIBRARY_PATH` and `catalyst_lib_path` in
   settings, for every Catalyst configuration (inline and in transit
   readers alike), so that all Catalyst numbers in Paper 2 come from one
   build.
2. Gray-Scott and `analysis-reader` must load the same VTK. Either rebuild
   `install-meshindex` against the patched install (cleanest; a harness
   change and a PR, per "Vignette scripts frozen" this counts as a build
   change rather than a script change), or apply the same `chrpath` RPATH
   swap used here. Without one of the two, the stock VTK Common loads next
   to the patched RemotingViews. That mix would very likely work, since the
   only difference is one inline header, but it is untested and a confound.
3. Bump the `MODULES.sh` / docs pins (`Testing/test_docs_pins.py`) if the
   build name is pinned there, and record the patched build in each run's
   metadata.
4. Rerun the 25 held inline Catalyst volume runs at today's limits. I expect
   the frame time at any P to be render plus composite (2-5 s at
   1024-16384 ranks; IceT pass 2.85 s measured at 16384) plus at most 0.2 s
   of sorting at 196,608 ranks. Startup and the
   other per-rank costs at 512-3328 nodes have not been measured with this
   build.
5. Optionally A/B one already-completed in transit Catalyst volume
   configuration, stock vs patched, to show its numbers do not move. At
   P<=1664 the stock sort costs at most about 2.4 s per frame there.
   Strictly, earlier Catalyst runs above about 1000 ranks include a sort
   cost the patched runs will not have.
6. Later: when Kitware releases a fix, move Shaheen and Ibex to that
   release and drop this build (James's decision).

## DRAFT Kitware report (for James to approve; not sent)

> **Subject:** vtkBlockSortHelper::Sort is O(P^3) and dominates ordered
> compositing at >= 4096 ranks (volume rendering in Catalyst)
>
> Hello,
>
> We see very slow parallel volume rendering in ParaView 6.2.1 at scale:
> about 40 minutes per frame with Catalyst at 16,384 MPI ranks on Shaheen
> III (HPE Cray EX, AMD Genoa, OSMesa/llvmpipe, 64 ranks per node), for a
> 4096^3 image dataset with one block per rank. The ray casting and IceT
> compositing take 2-5 s. The rest of the time is spent in
> `vtkOrderedCompositingHelper::ComputeSortOrder`, which
> `vtkIceTCompositePass` calls on every rank for every frame.
>
> `ComputeSortOrder*` calls `vtkBlockSortHelper::Sort`
> (`VTK/Rendering/Volume/vtkBlockSortHelper.h`). Its loop is commented
> "brute force for testing": it rescans the whole working set after every
> pick, which is O(P^3) comparisons. The code is unchanged in VTK master as
> of 28 Nov 2026 (`d08be5b9d6`); the loop dates from `876f9aeb07` (2020).
> The parallel-projection path uses the same function. Using OSPRay does
> not avoid it either, since `vtkPVRenderView::GetUseOrderedCompositing`
> does not depend on the render pass.
>
> Measurements (1 frame, 2048x2048, same nodes for stock and patched):
>
> | Ranks | Time in IceT pass outside render+composite, stock | patched |
> |---|---|---|
> | 1,024 | 0.39 s | 0.06 s |
> | 4,096 | 50.5 s | 0.08 s |
> | 16,384 | about 2,500 s (production runs) | 0.13 s |
>
> We patched `Sort` in our build. It evaluates
> `CompareBoundsOrderWithUncertainty` only on candidate pairs found with a
> uniform grid over the padded bounding boxes (the comparison is non-zero
> only for face-adjacent or overlapping boxes, so the candidates are a
> superset), then runs Kahn's topological sort with a min-heap on the input
> index. That reproduces exactly the order of the current loop (the
> lexicographically smallest topological order) in O(P log P + K). In our
> tests, every one of 10,240 in-situ calls at 1,024 and 4,096 ranks gave
> the identical order, and the images are byte-identical to stock. In a
> standalone test it takes 0.19 s for 196,608 blocks. We are happy to share
> the patch (one header, no API change) as a merge request if that helps.
>
> Could you confirm whether a fix for this is planned, and in which
> release? We would like to move our Shaheen III and Ibex installations to
> an official release that includes it.
>
> Cheers,
> James Kress

(James's sign-off rule is "Cheers," plus name for full messages. Kitware
ticket texts need his OK before sending.)

## Patch v2 (PR #203 review, 29 Nov 2026)

CodeRabbit raised five findings on PR #203 (branch `gs-pv-blocksort`),
and a self-review of the first fix raised more. Each one is answered in
`patches/paraview-6.2.1-blocksort.patch` v2 (sha256
`2ad289ac3561cd8ca91b96832bcdc15dd61ba739937ff1d480468e945e56265b`; it was
`1381058d...44f7` until the third review round, see below). The order is
still exactly the stock sort's.

| Finding | v1 behaviour | v2 |
|---|---|---|
| Box with overflowing squared extent ([-1e155, 1e155]) | NaN cast to `long long`, undefined behaviour (UBSan trap at -O0) | global path; `cellOf` clamps in floating point |
| Zero or subnormal squared extent | pad too small, can miss a real blocker (wrong order) | global path; pad 0.05 h rounded outward |
| 16,384 identical boxes | stores ~134M pairs (1 GiB) per rank | pairs evaluated as found, only edges kept, capped at 32 P + 1024 edges, then `SortBruteForce` |
| Complexity claim | "O(P log P + K)" | O(P log P + V + K) in pairs visited; timings called measured, not guaranteed; no time cap |
| Verify mode compared bounds | NaN singleton reported DIFFER | compares input positions through index proxies; says when the cap made it fall back |
| (self-review) Pair cap counted global pairs | n/a | first v2: 4096 bricks + 100 invalid boxes took the O(P^3) fallback (230 s); fixed by the edge cap |
| (CodeRabbit, 2nd round) Named timer | none | one vtkLogger scope `vtkBlockSortHelper::Sort` at `PARAVIEW_LOG_RENDERING_VERBOSITY`; `catalyst_timers.py` column `block_sort` |
| (CodeRabbit, 2nd round) Verify over budget | ran the reference twice | the fallback runs once and is timed; the proxy sort runs only when there is a grid order |
| (CodeRabbit, 3rd round) `PARAVIEW_LOG_RENDERING_VERBOSITY=OFF` | n/a | `VERBOSITY_OFF` (-9) is below every cutoff, so `1381058d` logged every sort at level -9; the scope is now inactive for OFF (test "edge 7c") |

Standalone check (`/scratch/kressjm/vv-pv-blocksort/unittest/`, UBSan and
plain builds): 391/391 layouts give the stock order. Each edge case fails
on v1, and edge 6 on the first v2; all pass on v2. Timing at -O2 is
unchanged: 0.0037 s at 4,096 blocks, and 0.19 s at 196,608 on an idle
login node.

On Shaheen, the first v2 build (pair cap version, same algorithm on these
layouts) gave the same result in verify mode at 1,024 and 4,096 ranks
(jobs 16306095, 16306096): 10,240 of 10,240 calls gave identical orders,
and the PNGs carry the same md5 as stock (`deff790c...`, `8742405e...`).
The v2 build of patch `1381058d` (built 11:46 UTC) was re-checked on
Shaheen (jobs 16309448, 16309449; 16 and 64 nodes):

| P | Variant | IceT pass median (s) | Residual median (s) | block_sort mean/max per frame (s) | Verify | PNG md5 |
|---|---|---|---|---|---|---|
| 1024 | patched2 | 3.99 | 0.064 | 0.001 / 0.002 | | `deff790c...` (= stock) |
| 1024 | verify2 | 5.87 | 0.438 | 0.368 / 0.386 (includes the reference sort) | 2048/2048 identical | same |
| 4096 | patched2 | 4.69 | 0.167 | 0.004 / 0.006 | | `8742405e...` (= stock) |
| 4096 | verify2 | 49.41 | 48.20 | 39.8 / 48.2 (includes the reference sort) | 8192/8192 identical | same |

The `block_sort` timer is on in these runs (`PARAVIEW_LOG_RENDERING_VERBOSITY=INFO`).
When it is off it costs one integer comparison; standalone grid times are
unchanged (0.0038 s at 4,096 blocks, 0.21 s at 196,608). Two limits remain,
documented and with no time fallback: pairs visited can reach O(P^2) for very
uneven layouts or many identical boxes, and pairs with G invalid boxes cost
O(G P). Neither applies to the sweep's brick layouts.

Third round (VERBOSITY_OFF fix, patch `2ad289ac`): blocksort2-build was
rebuilt from scratch with `sites/shaheen/build-paraview.sh --paraview-source`
(17:06 UTC; compiler check passed, `build-provenance.json` and
`PARAVIEW_SOURCE.txt` with the patch hashes in the install). Re-checked at
1,024 ranks (job 16316597): 2048/2048 identical orders in verify mode, PNG
`deff790c...` (= stock), `block_sort` 0.001 / 0.002 s per frame.

PR #203 (branch `gs-pv-blocksort`) holds both
patches: `paraview-6.2.1-blocksort-v1.patch` (31c26196, the sweep's install)
and `paraview-6.2.1-blocksort.patch` (v2). Their hashes are pinned, and a
test ties the generator's install to its patch. All CodeRabbit threads are
answered and resolved.

Installs: `software/paraview-6.2.1-gcc13-blocksort-build` (v1) is
unchanged and still used by the sweep. `software/paraview-6.2.1-gcc13-blocksort2-build`
is v2, with `build-provenance.json` and `PARAVIEW_SOURCE.txt`. Switching the
sweep to v2 takes the same steps as above: point `CATALYST_LIB_PATH` and
`config.bash` at blocksort2, relink or `chrpath` Gray-Scott and the
reader, and rebuild the staging tarball. The sweep's layouts are not
affected by these edge cases, so v1 results stay valid.
