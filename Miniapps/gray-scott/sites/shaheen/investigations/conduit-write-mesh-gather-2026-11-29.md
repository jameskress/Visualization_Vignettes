# Conduit `write_mesh` index all-gather, 29 Nov 2026

Follow-up to `fullscale-failures-investigation-2026-11-29.md` section 1 (inline
Ascent data at 3072 and 3328 nodes killed Out Of Memory). Nothing here was
posted upstream or changed in the sweep. The drafts at the end need James's
approval.

Terms:

* **Ranks**: MPI ranks of the simulation, 64 per node.
* **Gather** (here): `conduit::relay::mpi::all_gather_using_schema`, which gives
  every rank a copy of every rank's Conduit node. It all-gathers each rank's
  schema as JSON, parses one schema per rank on every rank, compacts them into
  a second copy (`Schema::compact_to`, where the killed ranks' stacks sit), then
  all-gathers the data.
* **Local index**: the Blueprint index one rank builds from its own domain with
  `blueprint::mesh::generate_index(mesh, ref_path, global_num_domains, idx)`:
  names and types of the coordsets, topologies and fields, `state/cycle`,
  `state/time`, `state/number_of_domains`. About 3.3 KB of schema JSON per rank
  for Gray-Scott (PMPI interposer, PR #153).
* **RSS high-water**: the simulation's own `getrusage` peak per rank
  (`perf/*/summary.json`, `rss_high_water_MB`), exact. **MaxRSS**: Slurm's
  sample of the largest task, every 30 s.
* **Node limit per rank**: `RealMemory` 361 GiB / 64 ranks = 5.64 GiB.
* **Stock / patched** (verification runs): the same Gray-Scott binary (the
  sweep's `install-meshindex/gray-scott`, sha256 `76658a0e...`) with, stock,
  the sweep's current libraries (GNU 13 Ascent 0.9.6 + #153, stock Conduit
  0.9.9) and, patched, Ascent 0.9.6 + #153 rebuilt the same way against Conduit
  0.9.9 + the patch below. Nothing else differs (`ldd` of both binaries is
  identical apart from the directory of those two libraries).

---

## 1. Same gather as #153? Double gathers?

**Same pattern and the same data, in a different place.**

| | Ascent (removed by #153) | Conduit `write_mesh` (this one) |
|---|---|---|
| Code | `AscentRuntime::AddPublishedMeshInfo()` -> `conduit::blueprint::mpi::mesh::generate_index` (`conduit_blueprint_mpi_mesh.cpp`) | `conduit::relay::mpi::io::blueprint::write_mesh` (`conduit_relay_io_blueprint.cpp` lines 1541-1572 at v0.9.9); the comment there says it is a copy of the MPI `generate_index` logic, duplicated to avoid a library dependency |
| What is gathered | each rank's local index, ref path `""` | each rank's local index, ref path = mesh name; same content for Gray-Scott |
| How | `all_gather_using_schema` to every rank, then a union (`Node::update`) per rank | identical |
| Who needs the result | nobody in our runs (`info()`, `save_info`, web UI) | only the one rank that writes the root file |
| When | every `Execute()`: every Ascent step of every pipeline | every relay extract save: each output step of `ascent_data` (and of any Ascent run that writes Blueprint data) |
| Cost | about 34-36 KB per rank in the job, on every rank | the same (fit below) |

`write_mesh` also all-gathers every rank's domain count through
`all_gather_using_schema` to pick the root-file writer (lines 1513-1532), one
small schema per rank per rank. Much smaller, same pattern; the patch replaces
it too.

**In the sweep (Ascent with #153), an `ascent_data` run has only Conduit's
gather**: one per output step, inside `RelayIOSave::execute` ->
`save_mesh` -> `write_mesh`. The render pipelines (volume, slices,
isosurface) have none left. The killed ranks' stacks show exactly that path.

**An unpatched stack (stock Ascent 0.9.6 + stock Conduit 0.9.9) would do both
on every `ascent_data` output step**: Ascent's at the start of `Execute()`,
then Conduit's in the extract. They run one after the other and each frees
its temporaries, so the time is doubled but the peak is about one gather, not
two: stock Ascent rendering at 196,608 ranks peaked at 6.95 GB per rank
(#1825), and #153 Ascent writing data at 196,608 ranks peaked at 7.18 GB
(MaxRSS). That is from the code and those two measurements, not from a run of
the unpatched stack writing data. Either one alone is enough to exceed the
node limit above about 155,000 ranks.

**Memory per rank, inline Ascent data, 4096^3 strong scaling** (sweep runs on
#153 Ascent + stock Conduit; the 2048-node and smaller runs completed):

| Nodes | Ranks | RSS high-water, mean (MB) | MaxRSS (GB) | Fits 5.64 GiB? |
|---|---|---|---|---|
| 256 | 16,384 | 920 | 0.93-0.99 | yes |
| 512 | 32,768 | 1,410 (this test, stock) | 1.16 | yes |
| 1024 | 65,536 | 2,528 | 2.63-2.65 | yes |
| 2048 | 131,072 | 4,859 | 5.03-5.05 | yes, 86% |
| 3072 | 196,608 | killed | 6.23-7.18 (killed in the first write) | no |
| 3328 | 212,992 | killed | 6.42-7.05 (killed) | no |
| 4096 | 262,144 | about 9,500 (fit) | | no |

Fit from the completed runs: RSS high-water = 0.20 GB + 36 KB x ranks
(65,536 to 131,072 ranks: 35.6 KB per extra rank; 16,384 to 65,536: 33 KB).
It predicts 7.2 GB at 196,608 ranks (measured 7.18 GB) and crosses the node
limit at about 156,000 ranks (about 2450 nodes). From the code, a rank holds
during the gather: the received JSON (P x 3.3 KB), P parsed schemas, their
compacted copy, and the gathered data; the measured 36 KB per rank is about
eleven times the JSON alone, as for Ascent's copy.

## 2. Upstream status (read-only, 29 Nov 2026)

* Conduit `develop` (head `aeefa9d`, 19 Nov 2026) still has both gathers in
  `write_mesh` unchanged (lines 1597-1650 there). The file's last change is
  #1724 (1 Nov 2026, silo compression options).
* No Conduit issue or PR mentions it (searched "write_mesh all_gather",
  "generate_index memory", "all_gather_using_schema", "save_mesh memory").
* Ascent #1825 (Ascent's copy) is open; Cyrus Harrison replied that an opt-in
  option is the preferred path and that a multi-step distributed union is
  possible. That would not touch Conduit's copy.

## 3. Patch

`/scratch/kressjm/vv-conduit-gather/patches/conduit-0.9.9-write-mesh-local-index.patch`
(sha256 `17413df8...07d6`, 3 hunks, against the v0.9.9 release tarball):

1. **Index**: each rank that has domains hashes its local index JSON
   (`std::hash` and the length). One `MPI_Allreduce(MPI_MAX)` of
   `{hash, ~hash, len, ~len}` gives the maximum and the minimum over the ranks
   with domains (ranks without send zeros). If they agree, every rank built the
   same index, the union is that index, and the writer uses its own
   (`bp_idx[mesh].update(local_bp_idx)`, the same call the union makes). If any
   rank differs, the original gather and union run unchanged. So the result is
   the same in every case, and the fast path needs O(1) memory.
2. **Root-file writer**: the lowest rank with a domain, from one
   `MPI_Allreduce(MPI_MIN)` of `par_rank` (or `par_size` if it has none),
   instead of all-gathering every rank's domain count. Same rank as before.
3. `#include <functional>` for `std::hash`.

This differs from #153 in one way, on purpose: #153 assumes every rank has the
same mesh shape; this checks it and falls back, so it can go upstream as is. A
hash collision between two different indexes of the same length would wrongly
take the fast path (probability about 2^-64 per pair of distinct indexes).

**Builds** (a login node, PrgEnv-gnu 8.6.0, gcc-native 13.2 = GCC 13.3.1, cmake
3.28.3, cray-mpich 8.1.32, Release, MPI and OpenMP on, 32-bit IDs):

* Conduit 0.9.9 + patch: `/scratch/kressjm/vv-conduit-gather/install/conduit-v0.9.9`
* Ascent 0.9.6 + #153 (source byte-identical to the sweep's, `git diff` only in
  `ascent_main_runtime.cpp`): `/scratch/kressjm/vv-conduit-gather/install/ascent-checkout`
* Other dependencies: symlinks to `software/ascent-0.9.6-gcc13-install`.
* Script `/scratch/kressjm/vv-conduit-gather/build_gnu.sh`, log `build_gnu.log`,
  provenance (modules, compiler stamps, tarball and patch hashes, commit) in
  `install/PROVENANCE.txt` and a copy plus the patch inside each install.
* Every `.so` in both installs carries only `GCC: (SUSE Linux) 13.3.1` in
  `.comment`, and `ldd` shows no CCE, `libcraymp`, libsci or Cray Fortran
  runtime library in any of the 27.

## 4. Verification

Configuration: the sweep's `paper2_strong_N2048_ascent_data_r01` script and
settings (4096^3 restart from `init_N1024_L4096`, relay extract to Blueprint
HDF5, Darshan, telemetry, the same environment), with only the node count, a
30 min limit, a run directory under `/scratch/kressjm/vv-conduit-gather/runs`,
the binary path, and one output step (`steps` 130001: the write at step
130000) changed; the sweep's reduction and lock blocks are removed.
Generator `mkjob.sh`, submissions in `submissions.tsv`.

**Output identical.** At 64 and 512 nodes, the stock and patched root files
have the same size, `h5diff` finds 0 differences in every dataset, and their
full `h5dump` output is identical (index, partition map of 4096 and 32,768
domains). The files differ in 399 bytes of HDF5 object metadata; a domain
file written by unchanged code differs between the two runs in 303 bytes the
same way, while `h5diff` of domain files 0, 1, 2047/16383 and the last finds
no difference. Root files kept in `/scratch/kressjm/vv-conduit-gather/evidence/`.

**Memory and write time per rank** (one output step):

| Nodes | Ranks | RSS high-water mean, stock -> patched (MB) | MaxRSS stock -> patched | Busiest node, median node peak (GiB) | Write step, stock -> patched (s) |
|---|---|---|---|---|---|
| 64 | 4,096 | 1,224 -> 1,221 | 1.01 GiB -> 1.21 GiB | 81.7 -> 81.9 | 16.3 -> 14.5 |
| 512 | 32,768 | 1,410 -> 334 | 1.16 GiB -> 342 MiB | 103.8 -> 36.1 | 10.7 -> 3.4 |
| 2048 | 131,072 | 4,852 -> 273 | 4.76 GiB -> 314 MiB | 318.6 -> 31.5 | 34.0 -> 8.4 |

At 64 nodes the gather is about 150 MB and the 256^3 block per rank
dominates, so the two agree within noise (MaxRSS is a 30 s sample; the
high-water figure is exact). At 512 nodes the patch removes 1.08 GB per rank
(33 KB per rank in the job) and 7 s per write; at 2048 nodes it removes
4.58 GB per rank (35 KB per rank in the job) and 26 s per write, and the
busiest node peaks at 33 GiB instead of 320 GiB of its 361. The 2048-node
stock run reproduces the sweep's 2048-node runs (4,859 MB) on the GNU build.
With the patch the per-rank peak no longer grows with the rank count
(1,221 MB at 4,096 ranks, where each rank's block is 64 times larger, 334 MB
at 32,768, 273 MB at 131,072), so 3072, 3328 and 4096 nodes should fit with
the same margin; that is an extrapolation, not a run. The 2048-node root
files are also identical (`h5diff` 0 differences, identical `h5dump`, same
2,110,365 bytes), as are domain files 1 and 131,071.

Jobs (`submissions.tsv`): 16298648/16298649 (64), 16298758/16298818 (512),
16298831/16300072 (2048, one at a time, each submitted with none of this
task's other jobs in the queue). All outputs deleted after measuring; only
the six root files are kept.

## 5. What a rerun of the six held runs would take

Not done; the sweep's binaries are unchanged.

1. **Deploy**: point the sweep's Conduit at the patched install and its Ascent
   at the Ascent rebuilt against it. The sweep binary's RPATH reads
   `/scratch/kressjm/vv-ascent-index/install/conduit-v0.9.9` (a symlink to the
   stock Conduit) and
   `software/ascent-0.9.6-gcc13-meshindex-install/ascent-checkout` (a symlink to
   the GNU Ascent since this morning); two symlink swaps, with an undo note
   like `SWAP-20261129.txt`. That changes every run that loads Conduit,
   including in transit readers that write data (hero `ascent_data`), so it
   should wait until no Ascent job is queued. No Gray-Scott rebuild.
2. **Comparability**: the patch shortens every Blueprint write (by 7 s per
   step at 32,768 ranks), so the strong `ascent_data` line should be redone on
   one build: 256, 1024 and 2048 nodes (9 runs, about 1,300 node-hours) plus
   the 6 held runs (3072 and 3328, about 3,200 node-hours at about 10 min
   each), and the 4096-node strong and weak `ascent_data` runs when they come
   up. The 2048-node runs of 26 Nov also ran on the CCE-built Ascent, so they
   are not comparable with the GNU build in any case.
3. **Disk**: a three-step strong run writes about 2.6-2.9 TB and 3 x ranks
   files (590,000 at 3072 nodes, 640,000 at 3328), so one at a time against
   the 2M-file quota, with the reduction deleting each before the next.
4. **Upstream**: the Conduit issue below; until Conduit releases a fix the
   patch has to be carried in `sites/shaheen/patches/` beside the Ascent one,
   with the "Building Ascent" README section extended to build Conduit from
   its tarball with the patch.

---

## Draft A: issue for LLNL/conduit (not posted)

**Title:** `relay::mpi::io::blueprint::write_mesh` all-gathers every rank's
Blueprint index: O(ranks) memory per rank, OOM at 200k ranks

**Summary.** In MPI builds, `write_mesh` (`conduit_relay_io_blueprint.cpp`,
lines 1541-1572 at v0.9.9, unchanged on `develop`) builds the root file's
index by running `relay::mpi::all_gather_using_schema` on every rank's local
`generate_index` result and unioning all of them, on every rank. Only the root
file writer uses the result. `all_gather_using_schema` receives every rank's
schema as JSON, parses one schema per rank, and compacts them into a second
copy, so each rank briefly holds about 36 KB per rank in the job, on every
save. A few lines earlier, `write_mesh` picks the root file writer by
all-gathering every rank's domain count the same way.

**Environment.** Conduit 0.9.9, Ascent 0.9.6 (relay extract,
`blueprint/mesh/hdf5`), GCC 13, Cray MPICH 8.1.32 on HPE Cray EX (AMD Genoa,
384 GB per node, 64 ranks per node), one uniform 3D domain per rank with two
fields.

**At scale.** Peak RSS per rank while saving grows with the number of ranks,
although each rank's domain shrinks (4096^3 grid, strong scaling):

| MPI ranks | Peak RSS per rank |
|---|---|
| 16,384 | 0.92 GB |
| 65,536 | 2.53 GB |
| 131,072 | 4.86 GB |
| 196,608 | 7.2 GB (out of memory, killed in `Schema::compact_to` under `write_mesh`) |
| 212,992 | 7.05 GB when killed |

That is about 0.2 GB plus 36 KB per rank in the job. On our nodes (5.6 GB
per rank at 64 ranks per node) no save fits above about 155,000 ranks.

**Local fix (attached patch against v0.9.9).** Keep the union, but skip the
gather when it cannot change anything: each rank hashes its local index JSON,
one `MPI_Allreduce(MPI_MAX)` of `{hash, ~hash, length, ~length}` gives the
maximum and minimum over the ranks with domains, and if they agree the writer
uses its own local index. Otherwise the existing gather runs. The writer is
chosen with one `MPI_Allreduce(MPI_MIN)` of the rank number. Results, stock vs
patched, one save of a 4096^3 grid:

| MPI ranks | Peak RSS per rank (mean) | Save time |
|---|---|---|
| 4,096 | 1,224 -> 1,221 MB | 16.3 -> 14.5 s |
| 32,768 | 1,410 -> 334 MB | 10.7 -> 3.4 s |
| 131,072 | 4,852 -> 273 MB | 34.0 -> 8.4 s |

The root files are identical (`h5diff`: no differences; identical `h5dump`)
at 4,096, 32,768 and 131,072 ranks.

**Suggestions.** Any of these would remove the O(ranks) cost:

- the uniformity check above, with the gather kept as the fallback;
- gathering only to the root file writer (`gather_using_schema`), which
  bounds the cost to one rank (still O(ranks) there);
- exchanging only the names that can differ (topologies, coordsets, fields,
  matsets) rather than full schemas.

`conduit::blueprint::mpi::mesh::generate_index` has the same all-gather (it is
the logic `write_mesh` copies); Ascent calls it on every execute, reported as
Alpine-DAV/ascent#1825.

Patch:

```diff
diff --git a/src/libs/relay/conduit_relay_io_blueprint.cpp b/src/libs/relay/conduit_relay_io_blueprint.cpp
--- a/src/libs/relay/conduit_relay_io_blueprint.cpp
+++ b/src/libs/relay/conduit_relay_io_blueprint.cpp
@@ -38,6 +38,7 @@
 #endif

 // std includes
+#include <functional>
 #include <limits>
 #include <set>

@@ -1513,21 +1514,16 @@
 #ifdef CONDUIT_RELAY_IO_MPI_ENABLED
     // Rank 0 could have an empty domain, so we have to check
     // to find someone with a data set to write out the root file.
-    Node out;
-    out = local_num_domains;
-    Node rcv;
-
-    mpi::all_gather_using_schema(out, rcv, mpi_comm);
-    root_file_writer = -1;
-    int* res_ptr = (int*)rcv.data_ptr();
-    for(int i = 0; i < par_size; ++i)
-    {
-        if(res_ptr[i] != 0)
-        {
-            root_file_writer = i;
-            break;
-        }
-    }
+    //
+    // Patched (Visualization_Vignettes, Nov 2026): the writer is the
+    // lowest rank that has a domain, found with one MPI_MIN reduction.
+    // all_gather_using_schema of every rank's domain count parsed one
+    // schema per rank on every rank: O(ranks) memory per rank.
+    int writer_candidate = (local_num_domains > 0) ? par_rank : par_size;
+    int lowest_candidate = par_size;
+    MPI_Allreduce(&writer_candidate, &lowest_candidate, 1,
+                  MPI_INT, MPI_MIN, mpi_comm);
+    root_file_writer = (lowest_candidate < par_size) ? lowest_candidate : -1;

     MPI_Barrier(mpi_comm);
 #endif
@@ -1552,6 +1548,43 @@
     // it is duplicated here b/c we dont want a circular dep
     // between conduit_blueprint_mpi and conduit_relay_io_mpi
 #ifdef CONDUIT_RELAY_IO_MPI_ENABLED
+    //
+    // Patched (Visualization_Vignettes, Nov 2026): the all-gather below
+    // gives every rank every rank's local index and parses all of them,
+    // O(ranks) memory per rank (about 33 KB per rank in the job: 7 GB per
+    // rank at 196,608 ranks, which ran the nodes out of memory), although
+    // only root_file_writer uses the result. When every rank that has
+    // domains built the same local index (every rank publishes the same
+    // topologies, coordsets and fields), the union is that index, so the
+    // gather is skipped. One MPI_MAX reduction of a hash and the length of
+    // each rank's index JSON (and their complements, which gives the
+    // minimum too) checks that; if any rank differs, the gather runs.
+    uint64 idx_chk[4] = {0, 0, 0, 0};
+    if(local_num_domains > 0)
+    {
+        const std::string idx_json = local_bp_idx.to_json();
+        const uint64 idx_hash = (uint64)std::hash<std::string>{}(idx_json);
+        const uint64 idx_len  = (uint64)idx_json.size();
+        idx_chk[0] = idx_hash;
+        idx_chk[1] = ~idx_hash;
+        idx_chk[2] = idx_len;
+        idx_chk[3] = ~idx_len;
+    }
+    uint64 idx_chk_max[4] = {0, 0, 0, 0};
+    MPI_Allreduce(idx_chk, idx_chk_max, 4, MPI_UINT64_T, MPI_MAX, mpi_comm);
+    // ranks without domains send zeros, which never win an MPI_MAX
+    const bool idx_same_on_all = (idx_chk_max[0] == ~idx_chk_max[1]) &&
+                                 (idx_chk_max[2] == ~idx_chk_max[3]);
+
+    if(idx_same_on_all)
+    {
+        if(local_num_domains > 0)
+        {
+            bp_idx[opts_mesh_name].update(local_bp_idx);
+        }
+    }
+    else
+    {
     // NOTE: do to save vs write cases, these updates should be
     // single mesh only
     Node gather_bp_idx;
@@ -1567,6 +1600,7 @@
         const Node &curr = itr.next();
         bp_idx[opts_mesh_name].update(curr);
     }
+    }
 #else
     // NOTE: do to save vs write cases, these updates should be
     // single mesh only
```

## Draft B: follow-up comment on Alpine-DAV/ascent#1825 (not posted)

> Thanks again @cyrush. One related finding for anyone hitting this: with
> `AddPublishedMeshInfo` patched, Ascent runs that save data with a relay
> extract still ran out of memory at 196,608 ranks, in a second copy of the
> same all-gather inside Conduit's MPI `write_mesh` (it builds the root file
> index from every rank's local index; Conduit's comment says it duplicates
> the MPI `generate_index` logic). Same data, same ~36 KB per rank in the job,
> once per save. I've reported it on Conduit as LLNL/conduit#NNNN with a
> patch that keeps the union but skips the gather when every rank's index is
> the same (root files identical; 4,852 -> 273 MB per rank at 131,072 ranks).
> An opt-in option for the published index would still be needed on the
> Ascent side.
>
> Cheers
