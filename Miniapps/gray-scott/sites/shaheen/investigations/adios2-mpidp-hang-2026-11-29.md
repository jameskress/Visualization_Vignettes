# ADIOS2 SST MPI data plane hang, two srun steps (29 Nov 2026)

Held-runs group 3 (`xport_transit_mpi_steps_f128_N0064_S004_*`). Investigation
asked for by James: "Why leave an issue when we get such good help from them."
Nothing was posted. The draft for Greg is at the end and needs James's OK.

## Result in one paragraph

Reproduced at 64 + 4 on both release_213 builds (8d7270164 and 52de5a205,
identical behaviour). It is not an SST scaling problem: **a process can hold at
most 127 intercommunicators made with `MPI_Comm_connect`/`MPI_Comm_accept` to
processes of another srun step (Cray MPICH 8.1.32 on Shaheen III); the 128th
connect/accept pair never completes, and neither side returns an error.** The
MPI data plane connects each reader rank once to every writer it reads from
and keeps that intercommunicator for the life of the stream, so a reader that
pulls from 128 writers hangs on its 128th. Because the connect runs in the
reader's single EVPath network thread, every read reply queued behind it is
stuck too, which is why the readers get most, but not all, of step 0 and
then nothing. A short MPI program without ADIOS2 shows the same limit.

## Runs (all in `/scratch/kressjm/vv-mpidp-hang`, log in `submissions.tsv`)

| Run | Job | ADIOS2 | Readers | Writers per reader | Result |
|---|---|---|---|---|---|
| `runs/a_8d_r32_v6` | 16298564 | release_213 8d7270164 | 32 (4 nodes x 8) | 128 | hangs within 60 s, cancelled after stacks |
| `runs/a_52_r32_v6` | 16298565 | release_213 52de5a205 | 32 (4 x 8) | 128 | hangs, identical counts and stacks |
| `runs/b_8d_r64_v6` | 16298795 | release_213 8d7270164 | 64 (4 x 16) | 64 | completes, 6 images, 51 s |
| `conntest` | 16298826 | none (plain MPI) | 1 client | 160 servers | see below |

All 64 + 4 runs are copies of the sweep's
`xport_transit_mpi_steps_f128_N0064_S004_ascent_render_r01` job (same modules,
OFI settings, `adios2.xml`, 2048^3 checkpoint, two srun steps with
`--network=job_vni`), with `SstVerbose=6`, no reduction job and no Darshan.
The binaries are copies of the sweep's `install-meshindex` with libadios2 from
each build in `$ORIGIN/../lib`; `ldd` shows no adios2 library from outside the
copy for either build (`setup.sh`). Known from before: the same launch at
8 + 4 (16 writers per reader) and the MPMD launch at 64 + 4 complete.

Threshold: 64 writers per reader works, 128 hangs, and the per-reader counts
put the limit at exactly the 128th connection (below). Disk use was small
(SST moves the step in memory; the run directories hold logs and stacks,
513 MB in total, mostly the binary copies).

## What the logs show (run a_8d_r32_v6; a_52_r32_v6 is the same)

From the data plane trace (`SstVerbose=6`; reader `reader.err`, writer
`sim.err`), counted 65 s after the run started and unchanged afterwards:

* Readers sent all 8192 read requests (2 per writer, u and v, 16 MiB each).
  Writers received 8160 of them and sent 8160 replies.
* `MPI_Comm_connect` returned ("Connecting to MPI Server", printed after the
  call) **127 times on each of readers 1 to 31** and 128 times on reader 0.
  Writers logged "Accepted client" 4064 times = 32 x 127.
* Exactly one writer per reader replied and never accepted: 32 writers, one
  per reader (reader 5 and writer 1911, reader 0 and writer 823, ...). In each
  case it is the reader's 128th distinct writer.
* Reader NIC receive bytes: 111 GB over the 4 reader nodes in the first 60 s,
  then 66 MB per node in the next 230 s (control traffic only). The earlier
  diagnosis run delivered 129.5 GB; how much arrives depends on how many
  second-field replies were already received before each reader's 128th
  connect.

## Stacks (gdb, `cap2/` in each run directory)

Both sides of the 128th pair are inside the connect/accept, waiting for each
other in the context-id exchange of the new intercommunicator. Reader 5,
EVPath network thread:

```
#3  MPIC_Sendrecv
#4  MPIR_Get_intercomm_contextid
#5  MPII_Comm_copy
#6  MPIR_Comm_dup_impl
#7  dynproc_create_intercomm.constprop
#8  MPIDI_OFI_mpi_comm_connect
#10 PMPI_Comm_connect
#11 MpiReadReplyHandler          (libadios2_core)
#12 CMact_on_data ... server_thread_func   (EVPath network thread)
```

Writer 1911 (its peer), EVPath network thread:

```
#3  MPIC_Sendrecv
#4  MPIR_Get_intercomm_contextid
#5  MPII_Comm_copy
#6  MPIR_Comm_dup_impl
#7  dynproc_create_intercomm.constprop
#8  MPIDI_OFI_mpi_comm_accept
#10 PMPI_Comm_accept
#11 MpiReadRequestHandler        (libadios2_core)
```

Writer 823 (reader 0's 128th) is in the same accept frames. Reader 0 is the
odd one: its 128th `MPI_Comm_connect` returned, but writer 823 never left
accept, so reader 0 waits forever in the `MPI_Recv` that follows
(`MpiReadReplyHandler` -> `PMPI_Recv`). The same frames were captured on
52de5a205 (reader 5 in connect, writer 1911 in accept).

The rest is a consequence:

* Reader main threads: `SstReader::BP5PerformGets` -> `SstWaitForCompletion`
  -> `MpiWaitForCompletion` -> `CMCondition_wait`.
* A healthy writer, 1910 (also read by reader 5): network thread in
  `PMPI_Send` from `MpiReadRequestHandler`, sending its second field to
  reader 5, whose network thread is stuck on writer 1911. This head-of-line
  blocking is why about 6 to 19% of step 0 never arrives.
* All writer main threads: step 65020 `SstWriter::EndStep` ->
  `SstInternalProvideTimestep` -> `CP_distributeDataFromRankZero` ->
  `PMPI_Bcast` (`QueueLimit=1`, `Block`, waiting for step 0 to be released).

## The limit without ADIOS2 (`conntest/conn_test.c`, job 16298826)

One server process per port (160 ranks on one node, each `MPI_Open_port` +
one `MPI_Comm_accept` on `MPI_COMM_SELF`), one client rank on another node
connecting to the ports in order, one int each way per connection, same
modules and OFI settings. `MPICH_SINGLE_HOST_ENABLED=0` is needed because each
step is on one node.

| Case | Connections that completed |
|---|---|
| two srun steps, client keeps every intercommunicator | **127**, the 128th hangs (client killed by `timeout` at 140 s) |
| two srun steps, client disconnects after each one | 160 of 160 (3.4 s) |
| one srun, client and servers in the same `MPI_COMM_WORLD`, all kept | 160 of 160 (0.5 s) |

So the limit is on intercommunicators held at once to processes outside the
caller's own world, not on connections made: disconnecting frees the slot,
and within one world (the MPMD launch) there is no limit at 160. 127 plus the
process's own world is 128, which looks like a 7-bit table index somewhere in
Cray MPICH's dynamic process code (a guess; we cannot see the source). Either
way it should fail with an error rather than hang.

## What this means for us

* Paper 2 is not affected: the scaling runs use RDMA, and the MPMD launch
  with the MPI data plane has no such limit.
* The two-step MPI launch works while every reader reads from at most 127
  writers. In the sweep's 64 + 4 configuration that means 64 or more readers
  (64 per reader completed). The held-runs recommendation for group 3 can
  change from "drop" to "rerun with 64 readers" if the transport matrix wants
  that cell, at the cost of one more difference from the other cells
  (32 readers everywhere else).
* The Cray MPICH behaviour is worth a report to HPE through KSL, with
  `conn_test.c` as the reproducer. Text for that is not drafted here.

## Possible ADIOS2-side changes (for Greg to judge)

From `source/adios2/toolkit/sst/dp/mpi_dp.c` (identical in 8d7270164 and
52de5a205):

* Each writer opens one port per reader cohort (`MpiInitWriterPerReader`),
  and each reader rank connects to each writer lazily on the first read
  (`MpiReadReplyHandler`: `MPI_Recv` on `MPI_COMM_NULL` fails, then
  `MPI_Comm_connect` over `MPI_COMM_SELF`), and keeps the intercommunicator
  in `CohortMpiComms[]` until the stream is destroyed. The writer mirrors this
  with `MPI_Comm_accept`. So each reader holds one intercommunicator per
  writer it reads from, and a writer one per reader that reads from it.
* Both the connect and the accept run inside EVPath message handlers on the
  single network thread, so one stuck pair stops all data-plane progress on
  that process, and nothing times out.
* Options: one collective connect/accept per reader cohort at open (one
  intercommunicator containing every writer and reader); or a cap on cached
  intercommunicators with disconnect of the least recently used (the
  disconnect case above made 160 connections in 3.4 s, about 21 ms each);
  or at least a check in `MpiGetPriority`/at open that declines the MPI data
  plane, or warns, when a reader may need more than 127 peers in another job
  step.

---

## Draft for Greg (James to approve; not posted)

Suggested venue: a **new issue** on ornladios/ADIOS2, cross-referenced from
#5272. It is a different problem from the metadata scaling there (MPI data
plane, not the control plane, and the root limit is in Cray MPICH), and #5272
is already long. If Greg would rather keep everything in one thread, the same
text works as a comment there with the first sentence changed.

Proposed title: **SST MPI data plane hangs when a reader reads from 128 or
more writers in another srun step (Cray MPICH intercommunicator limit)**

> Hi Greg,
>
> Here's a different one from #5272, this time the MPI data plane. With the
> simulation and the reader launched as two separate srun steps on Shaheen III
> (Cray MPICH 8.1.32, Slingshot 11), a 4096-writer : 32-reader run (128
> writers per reader) hangs in the first step. The same launch with 64
> writers per reader completes, as does the MPMD launch (one srun) at 128,
> and RDMA in either launch. Both release_213 at 8d7270164 and at 52de5a205
> behave identically. Engine parameters: `DataTransport=MPI`,
> `ControlModule=epoll`, `QueueLimit=1`, `QueueFullPolicy=Block`.
>
> With `SstVerbose=6`, every reader rank completes exactly 127
> `MPI_Comm_connect` calls in `MpiReadReplyHandler`, and the writers log
> 32 x 127 "Accepted client". For each reader, the writer it would connect to
> 128th has sent its read reply and never accepts. gdb shows both sides of
> that pair waiting for each other inside the connect/accept:
>
> ```
> reader 5 (network thread)              writer 1911 (network thread)
> MPIC_Sendrecv                          MPIC_Sendrecv
> MPIR_Get_intercomm_contextid           MPIR_Get_intercomm_contextid
> MPII_Comm_copy                         MPII_Comm_copy
> MPIR_Comm_dup_impl                     MPIR_Comm_dup_impl
> dynproc_create_intercomm               dynproc_create_intercomm
> MPIDI_OFI_mpi_comm_connect             MPIDI_OFI_mpi_comm_accept
> PMPI_Comm_connect                      PMPI_Comm_accept
> MpiReadReplyHandler                    MpiReadRequestHandler
> CMact_on_data ... server_thread_func   CMact_on_data ... server_thread_func
> ```
>
> Since that's the reader's only network thread, the read replies queued
> behind it (other writers' second field) never get received, so the readers
> end up with roughly 80 to 95% of the step and then sit at 0 MB/s until the
> time limit. One reader is slightly different: its 128th connect returned,
> but the writer stayed in accept, so it waits in the `MPI_Recv` after it.
>
> It reproduces without ADIOS2. A small test (attached) where one client
> rank connects to 160 server processes in another srun step, each with its
> own port and one `MPI_Comm_accept`, gets 127 connections and hangs on the
> 128th if it keeps the intercommunicators. If it disconnects after each one,
> all 160 complete, and with client and servers in the same
> `MPI_COMM_WORLD` all 160 complete while kept. So it looks like Cray MPICH
> allows 127 live intercommunicators to processes outside the caller's own
> world, and hangs rather than erroring on the next one. We'll report that to
> HPE.
>
> On the ADIOS2 side, mpi_dp keeps one intercommunicator per (reader rank,
> writer rank) pair for the life of the stream, made lazily inside the EVPath
> handlers, so any reader with 128 or more writers in another job step will
> hit this. I don't know which fix you'd prefer: a single collective
> connect/accept per reader cohort at open, a cap on cached
> intercommunicators with disconnects (connect plus disconnect costs about
> 21 ms per pair here), or just declining the MPI data plane, or warning,
> when the fan-in could pass 127 across job steps. We can test any of these
> at 4096 : 32, and it's quick to run.
>
> For us it's not urgent: the scaling runs use RDMA, and we can keep the
> fan-in at 64 for the two-step MPI case. But since the hang is silent, it
> seemed worth having on record.
>
> Cheers

Attachment for the issue: `/scratch/kressjm/vv-mpidp-hang/conntest/conn_test.c`
(standalone, about 70 lines) and the job script `conn_test.sbat` beside it.
