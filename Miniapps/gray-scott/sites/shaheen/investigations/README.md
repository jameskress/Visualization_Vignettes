# Investigations, Paper 2 sweep on Shaheen III (28-29 Nov 2026)

The November 2026 Paper 2 sweep held 72 runs that failed, hung or were far too
slow. These reports are the diagnosis of each group: the evidence, the
measurements, the options considered and what was decided. They were written
by scheduled and delegated Claude Code sessions and reviewed before anything
was changed or reported upstream. Node names are removed; job IDs and paths
are kept so the evidence can be found again on Shaheen.

| Report | Held runs | Cause | Outcome |
|---|---|---|---|
| [held-runs-investigation-2026-11-28.md](held-runs-investigation-2026-11-28.md) | inline Catalyst volume (25), inline Ascent volume (30), `xport_transit_mpi_steps` (6) | ParaView sort; Ascent built with CCE by mistake; Cray MPICH limit | see the three reports below; the CCE build is fixed by #201 (build provenance, #202) |
| [paraview-blocksort-2026-11-29.md](paraview-blocksort-2026-11-29.md) | inline Catalyst volume | VTK's `vtkBlockSortHelper::Sort` is O(P^3), run by every rank every frame (about 40 min per image at 16,384 ranks) | patched O(P log P) sort, same order and byte-identical images (#203); Kitware report to follow |
| [conduit-write-mesh-gather-2026-11-29.md](conduit-write-mesh-gather-2026-11-29.md) | inline Ascent data at 3072 and 3328 nodes (6) | Conduit's MPI `write_mesh` all-gathers every rank's Blueprint index (the same pattern #153 removed from Ascent) | patched; peak memory per rank 4,852 to 273 MB at 131,072 ranks, root files identical; reported as LLNL/conduit#1746, follow-up on Alpine-DAV/ascent#1825 |
| [adios2-mpidp-hang-2026-11-29.md](adios2-mpidp-hang-2026-11-29.md) | `xport_transit_mpi_steps` (6) | Cray MPICH hangs on the 128th intercommunicator to another srun step; ADIOS2's MPI data plane keeps one per reader-writer pair | reported as ornladios/ADIOS2#5365 and to HPE; not used by the scaling runs (RDMA) |
| [fullscale-failures-investigation-2026-11-29.md](fullscale-failures-investigation-2026-11-29.md) | Ascent data at 3072+ nodes, hero3072 Catalyst isosurface (3), hero3072 ADIOS2 data (2), the 4096-node probes | Conduit gather (above); reader nodes out of memory; disk quota (24 TiB per run, error hidden by the reader's cleanup) | Catalyst isosurface at hero3072 dropped as a limit; hero ADIOS2 data waits for a quota increase; #198, #199 |
| [perf-provenance-review-2026-12-08.md](perf-provenance-review-2026-12-08.md), [perf-provenance-literature-2026-12-08.md](perf-provenance-literature-2026-12-08.md) | all (collection review, not a failure) | runs recorded too little to tell software states apart or explain slow nights; candidates tested by A/B on 8 Dec 2026, with a literature review | collection plan for the final rerun (#257): run catalog and run.json (#253), generator additions (#254), miniapp timers (#255), build provenance (#256) |

The "Draft" sections inside the reports are the texts as proposed; the
posted versions are on the linked issues.
