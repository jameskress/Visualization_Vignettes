# Paper 2: literature review for performance measurement and provenance (8 Dec 2026)

Background for Paper 2's related-work section and for the collection plan
in [perf-provenance-review-2026-12-08.md](perf-provenance-review-2026-12-08.md)
(#257). Two research passes produced it, one on provenance and run tracking, one on
measurement on Cray EX. References were checked against primary or index
pages; anything not confirmed is marked "unconfirmed" or "unverified".
Notes in [brackets] are our own checks on Shaheen III. Verdicts:
**ADOPT** (use as is), **BORROW** (take the idea or format), **SKIP**.
The bias is toward what works without root on our stack.

## Conclusions folded into the proposals

Provenance and run tracking:
1. **Keep our own lightweight design.** Nothing existing covers a manifest
   that sees in-place swaps, a stack registry with a swap timeline, and an
   attempt catalog with supersession. The closest prior art:
   - Thicket (one metadata row per run, then group-by);
   - ReFrame 4.x (an SQLite results store with reference and tolerance);
   - Benchpark (stack spec -> experiment -> tagged result -> analysis).

   Our manifest -> registry -> catalog has the same layering, which
   supports the design. Cite them in related work.
2. **Use Adiak's key names for the common fields.** run.json is written
   once, before the run, so it holds the keys known then (`user`,
   `launchdate`, `executable`, `cmdline`, `jobsize`, `numhosts`,
   `mpi_library`). `walltime` is known only after the run: it comes from the
   post-run telemetry summary (sacct's `Elapsed` per step, in
   `<id>_telemetry.json`), and the catalog exports it under Adiak's name.
   **The catalog exports a Thicket-style frame** (one row per attempt).
3. **Name catalog relations after W3C PROV:**
   - attempt = Activity; install, binary and an attempt's results = Entity;
   - an attempt's results `wasGeneratedBy` the attempt and the attempt
     `used` its installs;
   - results with an "invalid" registry issue `wasInvalidatedBy` a review
     Activity (the finding that issue id records). In PROV-O the subject is
     the Entity and the object the Activity;
   - supersession is not invalidation: a rerun's results `wasRevisionOf`
     the set-aside attempt's results, which can still be valid;
   - an install swapped in place `wasRevisionOf` its predecessor.

   A PROV-JSON export is then a short off-node script. It lines up with
   ORNL's hpc-campaign provenance graphs.
4. **build-provenance.json follows Spack's `spec.json`:** name, version,
   compiler and version, variants, dependency hashes, one spec hash. The
   per-run real path + inode check stays, because a spec hash cannot see
   a symlink swap. [`spack/1.0.4` is a Shaheen module; if the stack is
   built with Spack, record its DAG hashes.]
5. **Status set and notes.** Use Sacred-style statuses (COMPLETED / FAILED /
   TIMED_OUT / INTERRUPTED; ours: completed / failed / no_status /
   no_output / not_run) and Sumatra-style reason / outcome / tags. The
   catalog has `slot_reason`; free-text notes per attempt are to add.
6. **At data deposit:** export the attempts as Workflow Run RO-Crates
   (Process Run profile), and consider an hpc-campaign `.aca` archive
   (Python >= 3.10, login node; format still 0.7) for the showcase outputs.
   Neither changes anything on compute nodes.
7. **XALT would have been a free cross-check.** [It is not installed on
   Shaheen III (checked 8 Dec).]
8. **Cite Pouchard et al. (IJHPCA 2019) and Hoefler & Belli (SC15)** for
   flagging runs from mixed software states instead of pooling them.

Measurement:
9. **Energy.** Take differences of the cumulative pm_counters energy at phase
   boundaries rather than integrating power. Check `freshness` and
   `generation`. Use intervals of at least 1 s (the HPE man page: 10 Hz
   sensor, inaccurate under ~100 ms). Record a 30-60 s idle baseline on
   the same nodes so static and dynamic energy can be separated. That
   static energy dominates the in transit cost is a hypothesis until that
   baseline is measured. Treat AMD `cpu_energy` (RAPL) as a
   modelled breakdown; node `energy` is the headline. Run one square-wave
   check of sensor delay on Genoa (McDaniel et al. 2026) for the methods
   section. Prior in situ energy work (Gamell SC13, Haldeman 2015,
   Adhinarayanan IPDPS17, Labasan IPDPS19) is modelled, or in situ vs post
   hoc. A measured inline vs in transit energy comparison at 4096 nodes
   would be new (check Labasan et al. first).
10. **Network.** Sample CXI pause, LLR replay and NACK counters (done in the
    extended sampler) and align them with the phase markers (THAPI CXI
    idea). Give `MPICH_OFI_CXI_COUNTER_REPORT=2` a COUNTER_FILE listing the
    same counters. The counters are per NIC, so attribution needs exclusive
    nodes (all our jobs are). Never combine `PAT_RT_PERFCTR` with these.
11. **Core counters.** Use perf stat user-mode events for IPC, plus FLOP and
    DRAM-fill proxies. Make no memory-bandwidth claim (uncore is blocked,
    LIKWID needs root). Use CrayPat only on separate profiling runs.
12. **I/O.**
    - Darshan with the heatmap module on every run.
    - DXT on diagnostic runs only (NERSC keeps it off by default).
    - Drishti on the file-based baselines, so the post hoc / ADIOS2 file
      baseline is not a straw man.
    - Lustre jobstats from KSL would add server-side I/O per job (not
      requested for Paper 2).
    - [Darshan in MPMD: one log for all programs, split by rank.]
13. **Noise.** Keep the sampler fork-free and off application cores. Cite the
    Blue Waters 1 Hz LDMS result and Hoefler SC10. Our own sampler showed the
    effect: the forking sampler made each simulation step 9 ms longer than the fork-free one at 1024 nodes (#214).
14. **Reporting.**
    - Follow Hoefler & Belli: medians with nonparametric confidence
      intervals, enough repeats, and interleaved repeats.
    - Record placement and explain outliers with counters (Bhatele SC13,
      Chunduri SC17).
    - Describe each configuration on the six axes of Childs et al. (IJHPCA
      2020).
    - Break overheads down as SENSEI does (init / per step / transfer /
      finalize / memory high-water; Ayachit SC16).
    - Keep Paper 1's node-hour cost metric (Kress ISC19/ISC20) and add
      node-joules.

# Part A. Provenance and run tracking for HPC experiments

(8 Dec 2026. Our checks in [brackets].)

No existing tool covers our whole design: a per-run manifest, a stack fingerprint with a timeline of in-place swaps, and a catalog of attempts with supersession flags. The verdict is to borrow vocabulary and fields from Adiak/Thicket, W3C PROV, Spack, ReFrame and RO-Crate, and keep our own lightweight implementation. That implementation must run on Python 3.6 on compute nodes and needs no root.

## A1. ORNL / Klasky group (ADIOS2 ecosystem)

### hpc-campaign / ADIOS2 Campaign Management (.aca)
- **Reference:** Podhorszki, Eisenhauer, Kurc, Gong, Liu, Chen, Gainaru, Dulac, Gu, Klasky. "HPC Campaign Management: Remote data access with user-defined error bound using ADIOS and ZFP." SCA '25, ACM, 91-95, 2025. https://doi.org/10.1145/3718350.3727199
- **Links:** software https://github.com/ornladios/hpc-campaign; docs https://hpc-campaign.readthedocs.io/en/stable/introduction.html; ADIOS2 docs https://adios2.readthedocs.io/en/latest/advanced/campaign_management.html
- **What it is:** Python scripts that build a small `.aca` archive of dataset metadata (BP5, HDF5, images, text). Each dataset gets a unique ID, and replicas are tracked across hosts. ADIOS2 built with `ADIOS2_USE_Campaign=ON` can read an archive like a dataset.
- **Provenance:** a new provenance API exports W3C PROV-JSON (Activities, Entities, Agents; `hpc:Image`/`hpc:Video`).
- **Status:** version 0.7, and the format is still changing. It needs Python >= 3.10 and adios2 >= 2.12, so it can run only from a login-node venv.
- **Scope:** it manages where data is and what it is, not software-stack provenance.
- **Verdict: BORROW now** (PROV-JSON vocabulary; "unique ID + replica history"). **Maybe ADOPT later** to share the final Paper 2 showcase outputs. Not a basis for the run catalog.

### Cheetah / Savanna (CODAR experiment management)
- **Reference:** Mehta, Allen, Wolf, Logan, Suchyta, Singhal, Choi, Takahashi, Huck, Yakushin, Sussman, Munson, Foster, Klasky. "A co-design framework for online data analysis and reduction." Concurrency and Computation: Practice and Experience 34(14), 2022. https://doi.org/10.1002/cpe.6519 ; https://codarcode.github.io/cheetah
- **What it is:** a Python campaign specification of parameter sweeps over coupled codes. Cheetah generates the campaign directory and Savanna launches the runs.
- **Verdict: BORROW ideas, SKIP the tool.** Take the campaign / sweep-group hierarchy and the per-run status files. Our feeder already does generation and launch, and whether Cheetah is still maintained on Cray EX is unconfirmed.

### Skel
- **Reference:** Logan, Klasky et al. "Skel: Generative Software for Producing Skeletal I/O Applications." IEEE e-Science Workshops, 191-198, 2011. https://www.osti.gov/biblio/1039097 (DOI unconfirmed)
- **What it is:** generates I/O benchmark skeletons from ADIOS XML descriptors.
- **Verdict: SKIP** (not a provenance tool).

### Chimbuko
- **Reference:** Kelly, Ha, Jeong, Huck, Van Dam, Tang, D'Imperio, Xu, Yoo, Kleese Van Dam, Xie, Malik, Choi. "Chimbuko: A Workflow-Level Scalable Performance Trace Analysis Tool." ISAV '20, 2020. https://arxiv.org/abs/2008.13742 ; https://www.osti.gov/biblio/1749896
- **What it is:** online anomaly detection on TAU traces streamed through ADIOS2.
- **Verdict: SKIP.** It needs TAU instrumentation of every program plus its own server processes, and it answers a different question.

### ProvEn
- **Reference:** Pouchard, Baldwin, Elsethagen, Jha, Raju, Stephan, Tang, Kleese Van Dam. "Computational reproducibility of scientific workflows at extreme scales." IJHPCA 33(5):763-776, 2019. https://doi.org/10.1177/1094342019839124
- **What it is:** pairs provenance with performance data to study performance reproducibility. Note that Klasky is not an author.
- **Verdict: BORROW the argument and cite it.** It is the closest published case for "results vary with the software stack".

### Automatic metadata capture (preprint)
- **Reference:** Shpilker, Pouchard. "Automatic Metadata Capture and Processing for High-Performance Workflows." arXiv:2506.15537, 2025. https://arxiv.org/abs/2506.15537
- **Verdict: cite** (related work).

## A2. Standards and data models

### W3C PROV-O / PROV-DM
- **Reference:** Lebo, Sahoo, McGuinness (eds.). "PROV-O: The PROV Ontology." W3C Recommendation, 30 Apr 2013. https://www.w3.org/TR/prov-o/
- **Relations we need:** `wasRevisionOf` (an install rebuilt in place), `wasInvalidatedBy` (a result Entity invalidated by a review Activity; supersession is `wasRevisionOf`, not invalidation), `used`, `wasGeneratedBy`.
- **Verdict: BORROW the vocabulary.** Map attempt = Activity and install/binary/output = Entity, so a PROV-JSON export (Python `prov` package, run off-node) is mechanical and lines up with hpc-campaign.

### ProvONE
- **Reference:** DataONE. "ProvONE: A PROV Extension Data Model for Scientific Workflow Provenance." https://purl.dataone.org/provone-v1-dev
- **Verdict: SKIP.** It models workflow-engine graphs; our pipeline is fixed.

### RO-Crate / Workflow Run RO-Crate
- **References:**
  - Soiland-Reyes, Sefton, Crosas et al. "Packaging research artefacts with RO-Crate." Data Science 5(2), 2022. https://doi.org/10.3233/DS-210053
  - Leo, Crusoe et al. "Recording provenance of workflow runs with RO-Crate." PLOS ONE 19(9):e0309210, 2024. https://doi.org/10.1371/journal.pone.0309210
- **Verdict: BORROW now, ADOPT at data deposit.** Keep run.json convertible to a Process Run Crate (CreateAction = attempt; SoftwareApplication with sha256 = install).

## A3. Capture tools

### Sciunit
- **Reference:** Ton That, Fils, Yuan, Malik. "Sciunits: Reusable Research Objects." IEEE e-Science 2017. https://doi.org/10.1109/eScience.2017.51
- **Verdict: SKIP.** It captures by ptrace, which does not fit 100k-rank srun jobs and would perturb timings.

### ReproZip
- **Reference:** Chirigati, Rampin, Shasha, Freire. "ReproZip: Computational Reproducibility With Ease." SIGMOD '16. https://doi.org/10.1145/2882903.2899401
- **Verdict: SKIP**, for the same reason as Sciunit.

### Spack
- **Reference:** Gamblin, LeGendre, Collette, Lee, Moody, de Supinski, Futral. "The Spack package manager: bringing order to HPC software chaos." SC15. https://doi.org/10.1145/2807591.2807623
- **What it offers:** a DAG hash per install, and `<prefix>/.spack/spec.json`.
- **Verdict: BORROW the format.** Model `build-provenance.json` on `spec.json`: name, version, compiler and version (this would have caught the CCE Ascent), variants, dependency hashes, and one spec hash. Spack's hash describes what was meant to be built and cannot see a swap in place, so we still need real path + inode (+ size and mtime). Those catch a swapped install or a replaced file, not an overwrite in place that keeps all four; only content hashes catch that (see the review, section 5.4).
- [Shaheen has `spack/1.0.4` as a module. If the software stack is built with Spack, run.json records the DAG hashes.]

### XALT / Lmod
- **Reference:** Agrawal, Fahey, McLay, James. "User Environment Tracking and Problem Detection with XALT." HUST '14, 32-40. https://doi.org/10.1109/HUST.2014.6 ; https://xalt.readthedocs.io
- **What it offers:** a site-wide record of executables, libraries and modules per job.
- **Verdict: would be a free cross-check.** [Checked 8 Dec 2026: XALT is NOT installed on Shaheen III (no module, no ld wrapper, nothing in job environments). SKIP.] Module state is captured from `LOADEDMODULES`, `PE_ENV` and `CRAY_*_VERSION`.

### Sumatra
- **Reference:** Davison. "Automated Capture of Experiment Context for Easier Reproducibility in Computational Research." CiSE 14(4), 2012. https://doi.org/10.1109/MCSE.2012.41
- **Verdict: BORROW its reason / outcome / tags fields; SKIP the tool.**

### Sacred / MLflow / DVC
- **References:**
  - Greff, Klein, Chovanec, Hutter, Schmidhuber. "The Sacred Infrastructure for Computational Research." SciPy 2017. https://doi.org/10.25080/shinma-7f4c6e7-008
  - Zaharia et al. "Accelerating the Machine Learning Lifecycle with MLflow." IEEE Data Eng. Bull. 41(4), 2018. https://www.cs.berkeley.edu/~alig/papers/mlflow.pdf
- **Verdict: BORROW conventions, SKIP the tools.** Take Sacred's status set and its per-run `run.json`, and MLflow's split into params / metrics / tags.

## A4. HPC benchmarking and performance-analysis frameworks

### ReFrame
- **References:**
  - Karakasis et al. "Enabling Continuous Testing of HPC Systems Using ReFrame." CCIS 1190, Springer, 49-68, 2020. https://doi.org/10.1007/978-3-030-44728-1_3
  - Docs: https://reframe-hpc.readthedocs.io
- **What it offers:** perflogs with reference and tolerance values; 4.x keeps results in an SQLite store (`--performance-compare`).
- **Verdict: BORROW** (closest prior art for the catalog). Mirror its session -> test case structure and its reference/tolerance columns. Do not move the harness to ReFrame mid-study.

### JUBE
- **Reference:** Lührs, Rohe, Schnurpfeil, Thust, Frings. "Flexible and Generic Workflow Management." ParCo 2015, IOS Press, 431-438, 2016. https://doi.org/10.3233/978-1-61499-621-7-431
- **Verdict: SKIP** (duplicates our generator and feeder).

### Caliper + Adiak
- **References:**
  - Boehme, Gamblin, Beckingsale, Bremer, Gimenez, LeGendre, Pearce, Schulz. "Caliper: Performance Introspection for HPC Software Stacks." SC16. https://doi.org/10.1109/SC.2016.46
  - Adiak: https://github.com/LLNL/Adiak
- **Verdict: BORROW Adiak's key names** (`user`, `launchdate`, `executable`, `cmdline`, `jobsize`, `numhosts`, `mpi_library`, `walltime`) and its categories. Instrumenting with Caliper is out of scope for this paper.

### Hatchet + Thicket
- **References:**
  - Bhatele, Brink, Gamblin. "Hatchet: Pruning the Overgrowth in Parallel Profiles." SC19. https://doi.org/10.1145/3295500.3356219
  - Brink, McKinsey, Boehme, Scully-Allison, Lumsden, Hawkins, Burgess, Lama, Luettgau, Isaacs, Taufer, Pearce. "Thicket: Seeing the Performance Experiment Forest for the Individual Run Trees." HPDC '23, 281-293. https://doi.org/10.1145/3588195.3592989
- **What Thicket offers:** one metadata row per run, then group-by on metadata. This is our catalog idea.
- **Verdict: BORROW the design.** Make the attempts table exportable as a Thicket-style metadata frame; Thicket itself is optional on the workstation (Python >= 3.11). Cite it as the closest published multi-run catalog.

### Benchpark
- **Reference:** Pearce, Scott, Becker, Haque, Hanford, Brink, Jacobsen, Poxon, Domke, Gamblin. "Towards Collaborative Continuous Benchmarking for HPC." SC-W '23. https://doi.org/10.1145/3624062.3624135
- **Verdict: BORROW the layering as validation** (stack spec -> experiment -> metadata-tagged result -> multi-run analysis, the same layering as our manifest -> registry -> catalog). SKIP adoption: it would mean rebuilding with Spack and Ramble.

### PerfFlowAspect
- **Reference:** Lisan, Patki, Brink, Parasyris, Gunnarson, Georgakoudis, Childs. "Enabling Lightweight Performance Analysis of Complex Scientific Workflows with PerfFlowAspect." SSDBM 2025. https://cdux.cs.uoregon.edu/pubs/AlizaSSDBM.pdf (DOI unconfirmed)
- **Verdict: SKIP for provenance.** It may be useful later for timelines across sim, SST and reader.

### Hoefler & Belli
- **Reference:** Hoefler, Belli. "Scientific Benchmarking of Parallel Computing Systems." SC15. https://doi.org/10.1145/2807591.2807644
- **Verdict: BORROW and cite** as the requirement: report the full environment, report variability, and never pool configurations.

# Part B. Performance measurement and monitoring on HPE Cray EX

(8 Dec 2026; references checked against primary or index pages. Our notes in [brackets].)

## B1. Slingshot / Cassini counters and congestion

- **De Sensi, Di Girolamo, McMahon, Roweth, Hoefler. "An In-Depth Analysis of the Slingshot Interconnect." SC20, 2020.** https://doi.org/10.1109/SC41405.2020.00039 (arXiv:2008.08886). Standard Slingshot reference: tests on a 1024-node system found congestion control works under steady and bursty load, and applications are far less hurt than on Aries. **BORROW**: framing and congestion test method. Verify isolation with our own counters, because that study used Slingshot-10 era hardware at small scale.
- **HPE. "HPE Cray Cassini Performance Counters User Guide" (S-9929), CPE 24.11.** https://cpe.ext.hpe.com/docs/24.11/getting_started/HPE-Cassini-Performance-Counters.html. Defines 12 counter groups and 1,427 events. It says how to read them:
  - the stall-to-flit ratio indicates congestion;
  - `HNI_RX_PAUSED` / `HNI_TX_PAUSED` indicate back-pressure;
  - `PCT_*_NACKS` indicate the target's resources are exhausted;
  - LLR replay counts indicate link quality.

  The counters are per NIC, so only exclusive nodes give clean attribution. Do not combine `MPICH_OFI_CXI_*` with `PAT_RT_PERFCTR`. **ADOPT** as the dictionary for our sysfs samples.
- **HPE. `intro_mpi(3)`, Cray MPICH, CPE 24.11: `MPICH_OFI_CXI_COUNTER_REPORT` / `_FILE` / `_VERBOSE`.** https://cpe.ext.hpe.com/docs/24.11/mpt/mpich/intro_mpi.html. Levels 0-5; level 2 gives min/mean/max deltas. `COUNTER_FILE` takes a custom counter list. **ADOPT**: level 2 with a file listing the pause, LLR and NACK counters. [The sweep already uses level 2 with the default list.]
- **Nichols, Applencourt. "Extending THAPI with CXI Hardware Counter Sampling for High Resolution NIC Telemetry." ProTools workshop at SC25, 2025.** https://sc25.supercomputing.org/proceedings/workshops/workshop_pages/ws_prot104.html. Periodic Cassini sampling aligned with trace timelines; negligible overhead. **BORROW** the idea: align our 1 Hz CXI samples with the phase markers (simulation, render, staging).
- **Piarulli, Faltelli, Pleiter, Sivalingam, Zhang, Zhao, Turisini, Iannone, Artigiani, De Sensi. "Characterizing the Impact of Congestion in Modern HPC Interconnects." arXiv:2604.11432, 2026 (preprint).** https://arxiv.org/abs/2604.11432. **BORROW**, related work only.
- **OVIS LDMS samplers `slingshot_metrics` and `cxi_sampler`.** https://ovis-hpc.readthedocs.io/projects/ldms/en/latest/rst_man/src/sampler/slingshot_metrics/ldms-sampler_slingshot_metrics.html. **SKIP** as a data source (we cannot read the site store). **BORROW** its counter selection.
- I found no peer-reviewed study that attributes congestion with CXI counters on Frontier or Perlmutter (*unverified*; ORNL slides suggest the work is in progress).

## B2. Power and energy on Cray EX, and the energy of in situ

- **HPE. `cray_pm(5)`, `cray_rapl(5)`, CPE 25.09.** https://cpe.ext.hpe.com/docs/25.09/performance-tools/man5/cray_pm.html. Node power is sampled at about 10 Hz, and figures for regions shorter than about 100 ms "may be inaccurate". It exposes `freshness` and `generation`. RAPL counters are 32-bit and wrap. Collecting through CrayPat or PAPI is described as having "significant overhead". **ADOPT**: take differences of the cumulative energy counter at phase boundaries, check `freshness` and `generation`, and keep each measured interval at 1 s or more.
- **Martin, Kappel et al. "Cray XC30 Power Monitoring and Management." CUG 2014.** https://cug.org/proceedings/cug2014_proceedings/includes/files/pap130.pdf. The origin of `/sys/cray/pm_counters`; co-authors *unverified*. **BORROW** as the citation for the interface.
- **McDaniel, Jantz, Sharma, Abbott, Martin, Khandekar, Neth, Villasenor Alvarez, Kashi, Elwasif, Hernandez. "Fine-Grained Power and Energy Attribution on AMD GPU/APU-Based Exascale Nodes." arXiv:2604.06056, 2026 (preprint).** https://arxiv.org/abs/2604.06056. Uses square-wave loads to measure the delay and aliasing of Cray PM sensors. PM accuracy is about 5% on Frontier. **BORROW**: one square-wave check on Genoa nodes for our methods section.
- **Gamell, Rodero, Parashar et al. "Exploring Power Behaviors and Trade-offs of In-situ Data Analytics." SC13, 2013.** https://doi.org/10.1145/2503210.2503303. A power model of in situ vs in transit analytics for S3D on Titan. **BORROW**: it is the direct ancestor of an inline vs in transit energy study, and it must be cited. Its figures are modelled; our measured node energy at 4096 nodes would be new.
- **Haldeman, Rodero, Parashar, Ramos et al. "Exploring energy-performance-quality tradeoffs for scientific workflows with in-situ data analyses." Computer Science - Research and Development 30:207-218, 2015.** https://doi.org/10.1007/s00450-014-0268-6. **BORROW**, related work.
- **Adhinarayanan, Feng, Rogers, Ahrens, Pakin. "Characterizing and Modeling Power and Energy for Extreme-Scale In-Situ Visualization." IPDPS 2017, 978-987.** https://synergy.cs.vt.edu/pubs/papers/adhinarayanan-characterizing-ipdps17.pdf (DOI *unverified*). Also the HPPAC 2015 paper and an SC15 poster: in situ vs post hoc energy savings of 43-93%. They do **not** compare inline with in transit, which is our gap. **BORROW**: their models and baselines.
- **Labasan, Larsen, Childs, Rountree. "Power and Performance Tradeoffs for Visualization Algorithms." IPDPS 2019, 325-334.** https://doi.org/10.1109/IPDPS.2019.00042. Visualization algorithms split into power-sensitive and power-insensitive groups under power caps. **BORROW** the groups to explain why visualization nodes draw less power per node than simulation nodes. [Check this work first for an energy study.]
- **Schöne, Ilsche, Bielert, Velten, Schmidl, Hackenberg. "Energy Efficiency Aspects of the AMD Zen 2 Architecture." IEEE CLUSTER 2021.** https://doi.org/10.1109/Cluster48925.2021.00087. AMD RAPL is modelled, not measured (check the PDF before quoting). **BORROW** as a caveat: report pm_counters `cpu_energy` only as a breakdown; node `energy` is the headline figure.
- **Simsek, Piccinali, Ciorba. "Accurate Measurement of Application-level Energy Consumption for Energy-Aware Large-Scale Simulations." SC23 Workshops.** https://arxiv.org/abs/2312.05102. Slurm job energy includes setup and teardown. **BORROW**: measure phases ourselves; keep Slurm energy only as a sanity total.
- **Kulkarni et al. (CEEC). "Harvesting energy consumption on European HPC systems." arXiv:2511.03029, 2025.** https://arxiv.org/abs/2511.03029. LUMI (Cray EX) practice. **BORROW** its reporting metrics.

## B3. Core counters without root

- **Terpstra, Jagode, You, Dongarra. "Collecting Performance Data with PAPI-C." Tools for HPC 2009, Springer 2010, 157-173.** https://doi.org/10.1007/978-3-642-11261-4_11. Basis of the `cray_pm`, `cray_rapl` and `cray_cassini` components. **ADOPT** as the citation and as the API for any in-process reads.
- **CrayPat / perftools (`pat_run`).** No independent overhead study found. **BORROW**: profiling runs only, never timed runs.
- **`perf stat` in user mode.** Core events work without root; `amd_df` and uncore events do not (LIKWID maintainers: paranoid 0 or a daemon is needed; https://github.com/RRZE-HPC/likwid/issues/613). **ADOPT** for IPC (and FLOP and DRAM-fill proxies). **SKIP** any claim about memory bandwidth.
- **LIKWID.** **SKIP** on Shaheen (its useful groups need uncore access).

## B4. I/O

- **Snyder, Carns, Harms, Ross, Lockwood, Wright. "Modular HPC I/O Characterization with Darshan." ESPT at SC16, 9-17.** https://www.osti.gov/biblio/1366455. The heatmap module (3.3+) gives cheap I/O-over-time histograms. **ADOPT**: Darshan with heatmap on every run.
- **Xu, Snyder et al. "DXT: Darshan eXtended Tracing." CUG 2017.** https://cug.org/proceedings/cug2017_proceedings.orig/includes/files/pap105s2-file1.pdf. NERSC leaves DXT off by default because of its overhead (https://docs.nersc.gov/tools/performance/darshan/dxt). **BORROW**: diagnostic runs only.
- **Bez, Ather, Byna. "Drishti: Guiding End-Users in the I/O Optimization Journey." PDSW at SC22.** https://doi.org/10.1109/PDSW56643.2022.00006. **ADOPT** as a post pass on the post hoc / ADIOS2 file baselines, so the file baseline is not a straw man.
- **Lustre jobstats** (Lustre manual; LASSi, arXiv:1906.03884). Server-side, keyed by `SLURM_JOB_ID`. **BORROW** (later, not for Paper 2): ask KSL for per-job exports of the headline runs.
- **Darshan in MPMD launches.** No documentation found. [Measured on 8 Dec 2026: an MPMD sweep run has one log, nprocs 4128 = 4096 simulation + 32 reader ranks, named after gray-scott. Jobs that launch each program with its own srun get one log per program.]

## B5. Continuous monitoring and noise

- **Agelastos, Allan, Brandt et al. "The Lightweight Distributed Metric Service..." SC14, 154-165.** https://doi.org/10.1109/SC.2014.18. On Blue Waters, 1 s sampling had no significant effect on MILC (2774 nodes). Synchronized sampling reduces jitter. **BORROW**: support for our 1 Hz sampler; keep our own on/off A/B.
- **Bautista et al. "Collecting, Monitoring, and Analyzing Facility and Systems Data at NERSC" (OMNI), ICPP Workshops 2019.** https://doi.org/10.1145/3339186.3339213. **SKIP** (centre-scale infrastructure).
- **Netti et al. "DCDB Wintermute." HPDC 2020.** https://doi.org/10.1145/3369583.3392674. **Bartolini et al. ExaMon, ICPP Workshops 2019.** https://doi.org/10.1145/3339186.3339215. **SKIP** (both need operator access).
- **collectl, Prometheus/node_exporter.** **SKIP**. State in the paper that site daemons (ldmsd, collectl) run on every node, so their noise is common to all modes.
- **Petrini, Kerbyson, Pakin. SC03** (https://doi.org/10.1145/1048935.1050204); **Hoefler, Schneider, Lumsdaine. SC10** (https://unixer.de/publications/index.php?pub=108); **Morari et al. IPDPS 2011** (https://doi.org/10.1109/IPDPS.2011.84). Operating-system noise. **BORROW**: the sampler should be fork-free and run on a core no rank uses. [We found exactly this: the forking sampler cost +9 ms/step at 1024 nodes, fixed in #214.]

## B6. Methodology for in situ / in transit studies, and variability

- **Childs et al. "A terminology for in situ visualization and analysis systems." IJHPCA 34(6):676-691, 2020.** https://doi.org/10.1177/1094342020935991. **ADOPT**: describe every configuration on its six axes.
- **Kress, Larsen, Choi, Kim, Wolf, Podhorszki, Klasky, Childs, Pugmire. "Comparing the Efficiency of In Situ Visualization Paradigms at Scale." ISC 2019.** https://doi.org/10.1007/978-3-030-20656-7_6. **Kress et al. "Opportunities for Cost Savings with In-Transit Visualization." ISC 2020.** https://doi.org/10.1007/978-3-030-50743-5_8. **Kress. PhD dissertation, University of Oregon, 2020.** https://cdux.cs.uoregon.edu/pubs/KressDissertation.pdf. **ADOPT** the node-hour cost metric for continuity; node-joules is the next axis.
- **Ayachit et al. "Performance Analysis, Design Considerations, and Applications of Extreme-Scale In Situ Infrastructures." SC16.** https://doi.org/10.1109/SC.2016.78. **BORROW** its overhead split: init / per step / transfer / finalize / memory high-water.
- **Dorier, Antoniu, Cappello, Snir, Orf. "Damaris..." CLUSTER 2012.** https://doi.org/10.1109/CLUSTER.2012.26. **BORROW**: report per-step variance (jitter), not only means.
- **Dreher, Peterka. "Decaf..." ANL/MCS-TM-371, 2017.** https://www.osti.gov/biblio/1372113. Related work only.
- **Hoefler, Belli. "Scientific Benchmarking of Parallel Computing Systems." SC15.** https://doi.org/10.1145/2807591.2807644. **ADOPT** as the reporting checklist: medians with nonparametric confidence intervals, enough repeats, state the baseline, record the environment.
- **Bhatele, Mohror, Langer, Isaacs. "There Goes the Neighborhood." SC13.** https://doi.org/10.1145/2503210.2503247. **Chunduri, Harms et al. "Run-to-Run Variability on Xeon Phi Based Cray XC Systems." SC17.** https://doi.org/10.1145/3126908.3126926. **ADOPT** as justification for recording placement, interleaving repeats, and explaining outliers with counters.
