# Running the vignette suite: every machine, both tools

One document for the workstation, Ibex, Shaheen `workq` and Shaheen `ppn`,
for ParaView and VisIt, online and air-gapped.

If you read nothing else, read section 1. Every failure worth having is in
the setup, not the vignettes.

- [1. The four things every machine needs](#1-the-four-things-every-machine-needs)
- [2. The Python environment](#2-the-python-environment)
- [3. Data and generated fixtures](#3-data-and-generated-fixtures)
- [4. Local workstation](#4-local-workstation)
- [5. Ibex](#5-ibex)
- [6. Shaheen III, CPU (`workq`)](#6-shaheen-iii-cpu-workq)
- [7. Shaheen III, GPU (`ppn`)](#7-shaheen-iii-gpu-ppn)
- [8. Air-gapped machines](#8-air-gapped-machines)
- [9. Recording a run](#9-recording-a-run)
- [10. What to expect the first time](#10-what-to-expect-the-first-time)
- [11. Troubleshooting](#11-troubleshooting)
- [12. Testing a new ParaView or VisIt build](#12-testing-a-new-paraview-or-visit-build)
- [13. Gray-Scott builds for the in situ vignettes](#13-gray-scott-builds-for-the-in-situ-vignettes)

---

## 1. The four things every machine needs

In this order. Each one fails loudly if you skip it, which is the point.

| | What | Check |
| :--- | :--- | :--- |
| 1 | The repository, on the right branch | `git log --oneline -1` |
| 2 | A Python **3.9 or newer** venv with five packages | `python -c "import pandas, numpy, PIL, matplotlib, psutil"` |
| 3 | The data | `ls data/noise.silo data/varying_data` |
| 4 | The generated fixtures | `python3 Testing/prepare_machine.py --check` |

Step 4 is the gate. `test_suite.py` runs it as a preflight and refuses to
start if it fails, because every way a stale fixture goes wrong looks like a
regression in a vignette rather than a setup problem.

Exit codes from `--check`:

| Code | Meaning | Do |
| ---: | :--- | :--- |
| 0 | ready | run |
| 3 | only ex06's 5.7 GB data is absent | run; ex06 reports SKIPPED |
| 1 | a fixture is missing or stale | `python3 Testing/prepare_machine.py` (add `--force` after a module change) |

---

## 2. The Python environment

**The one thing people get wrong.** The wheels must match the `python3` that
creates the venv. That is a plain Python, **not** ParaView's and **not**
VisIt's. `test_suite.py` imports pandas, numpy, PIL, matplotlib and psutil;
the vignettes run inside `pvbatch` or the VisIt CLI and import only the
standard library, deliberately, so that one `vignette_common.py` works under
three interpreters.

For reference, the bundled interpreters are ParaView 6.2.1 → Python 3.12 and
VisIt 3.5.0 → Python 3.13 (3.4.2 bundled 3.9). Neither is the one you build
the venv with.

**Check before you build anything:**

```bash
python3 --version
```

Shaheen's login nodes answer `3.6.15`. That is too old: pip resolves to
pandas 1.1.5 and matplotlib 3.3.4 from 2020 and nothing tells you. Load a
newer module first:

```bash
module avail python
module load python/<newer>
python3 --version          # confirm 3.9+
```

Then, one venv per tool so the two suites cannot disturb each other:

```bash
python3 -m venv $SCRATCH/testing_paraview_env
source $SCRATCH/testing_paraview_env/bin/activate
pip install pandas numpy pillow matplotlib psutil
python -c "import pandas, numpy, PIL, matplotlib, psutil; print('deps ok')"
deactivate

python3 -m venv $SCRATCH/testing_visit_env
source $SCRATCH/testing_visit_env/bin/activate
pip install pandas numpy pillow matplotlib psutil
deactivate
```

A venv is not relocatable: it hard-codes its own path and interpreter into
`bin/activate` and every console script. Build it on the machine that will
use it. For machines with no network, see section 8.

Without `pillow` the image gate does not run at all. Without `psutil` the
memory and CPU metrics are omitted rather than recorded wrongly. Both are
silent losses of a gate, which is why they are not optional.

---

## 3. Data and generated fixtures

**Shipped with the repository** (about 30 MB, already there after a clone):
`data/noise.silo`, `data/varying_data/`, `data/varying.visit`.

**Fetched once**, 4.3 GB download extracting to 5.7 GB, needed only by ex06:

```bash
cd data && bash fetchData.sh
```

Skip it if you do not want ex06. It will report SKIPPED and the others
run normally, and `--check` returns 3 rather than 1.

**Generated per machine**, never committed, because each is version-locked or
path-locked and none announces a mismatch:

```bash
module load paraview        # and visit, if you want both prepared
python3 Testing/prepare_machine.py
```

That builds `data/topologies/`, `data/varying_series_xml/`,
`ex11_state.pvsm` (ParaView) and `ex11_visit.session` + `ex11_series.visit`
(VisIt). A tool that is not loaded is skipped with a note, not an error, so
running it with only one module loaded is fine; run it again after loading
the other.

The `No matching writer found for extension: vth` line during generation is
expected. ParaView 6.1 dropped that writer, the generator falls through to
`.vthb`, and the manifest records what it actually wrote.

---

## 4. Local workstation

```bash
export PARAVIEW_PATH=$HOME/packages/ParaView-6.2.1-MPI-Linux-Python3.12-x86_64/bin
source ~/testing_paraview_env/bin/activate
cd Testing
export VV_SUMMARY_RUN="local-$(date +%s)-$$"   # one token per run: the ex11 call merges into this report
python test_suite.py ../ --test_type ParaView --paraview_version 6.2.1 \
  --machine_name $(hostname) \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

ex11 separately, because it verifies the on-display path a GUI user takes and
fails when forced offscreen, and `--no-offscreen` applies to the whole
invocation. `--merge-summary` adds ex11 to the summary report the first call
wrote (same `VV_SUMMARY_RUN`) instead of replacing it:

```bash
XVFB_SCREEN=1280x1280x24 ../Scripts/run_with_display.sh \
  python test_suite.py ../ --test_type ParaView --paraview_version 6.2.1 \
    --machine_name $(hostname) --test_number 11 --no-offscreen --merge-summary --timeout 1800
```

VisIt, same split. After a change of VisIt version, regenerate ex11's
session first, since it is version-locked to the VisIt that wrote it:

```bash
export VISIT_PATH=$HOME/packages/visit3_5_0.linux-x86_64/bin
source ~/testing_visit_env/bin/activate
python3 prepare_machine.py --tool VisIt --force   # after a VisIt version change
export VV_SUMMARY_RUN="local-$(date +%s)-$$"   # one token per run: the ex11 call merges into this report
python test_suite.py ../ --test_type VisIt --visit_version 3.5.0 \
  --machine_name $(hostname) \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800

XVFB_SCREEN=1024x1024x24 ../Scripts/run_with_display.sh \
  python test_suite.py ../ --test_type VisIt --visit_version 3.5.0 \
    --machine_name $(hostname) --test_number 11 --merge-summary --timeout 1800
```

No `--image-tolerance` locally: the baselines were blessed on this hardware,
so the default 0.001 is the right gate. Everywhere else, see section 10.

About 6 minutes per suite, of which ex06 is half.

**A record is only as quiet as the machine.** The 21 Oct 2026 workstation
record took three attempts. With a 24-day-old Omniverse `kit` process holding
three cores, every ParaView vignette came out 3 s slower; removed with
`manage_metrics.py --remove-run <id> -y` (exact; `git diff` shows what went).
With `kit` stopped but the Claude desktop app open, still 40 to 120% slower on
the quick vignettes: its GPU process shares the display GPU, and pausing it
alone cut GLX context creation from 1.36 s to 0.9 s. With that app and the VNC
viewer closed, from a plain terminal (load 1.5): every gate passes, ex06 is
faster than September (185 s against 192 s) and the quick vignettes carry about
one extra second each, which is what creating GLX contexts costs on this
41-day-old X session with four monitors. That is the record. VisIt renders
without X and never moved. So a clean workstation record is taken from a
plain terminal with the desktop quiet, from the repository root (not
`Testing/`, where the commands above leave you):

```bash
cd "$(git rev-parse --show-toplevel)"
export PARAVIEW_PATH=$HOME/packages/ParaView-6.2.1-MPI-Linux-Python3.12-x86_64/bin
export VISIT_PATH=$HOME/packages/visit3_5_0.linux-x86_64/bin
Testing/record_local_run.sh "KW61316-$(date +%F)" KW61316.kaust.edu.sa
```

The id is the record's date (the 21 Oct 2026 one is `KW61316-2026-10-21`).
An id that already exists is replaced, so reusing an old one would
overwrite that earlier record.

`record_local_run.sh` removes any earlier record with that id, runs both
suites (VisIt's ex11 under Xvfb), and prints the gate and performance
verdicts; commit the `performance_metrics_<machine>.json` files it changed.

### A Windows workstation (render-01, 30 Nov 2026)

The suite runs natively on Windows 11; nothing goes through WSL. What it
needs, as installed on render-01 from the official installers:

| What | render-01 |
| :--- | :--- |
| ParaView, **MPI build** (the plain build has no MPI) | `ParaView-6.2.1-MPI-Windows-Python3.12-msvc2017-AMD64.msi` |
| VisIt | `visit3_5_0.win11.exe` |
| MS-MPI runtime 10.1.3 (an older HPC Pack mpiexec is not enough) | `msmpisetup.exe` from Microsoft |
| ffmpeg, for ex02 to ex04's movies | BtbN's `ffmpeg-n8.1-latest-win64-gpl-8.1.zip` |
| Python 3.12 venv with pandas, numpy, pillow, matplotlib, psutil | `C:\vv\venv` |

The ex06 data unpacks with Windows' own `tar -xf`; `fetchData.sh` is bash,
so download the zip it names with `curl.exe` and unpack it in `data\`.
Then `prepare_machine.py` builds the fixtures as on Linux.

Each site keeps its paths in `Testing\sites\<site>\site.ps1`; dot-source it,
then record with the PowerShell script:

```powershell
. C:\vv\Visualization_Vignettes\Testing\sites\render01\site.ps1
C:\vv\Visualization_Vignettes\Testing\record_local_run.ps1 render01-gpu-A6000-2026-11-30 render01-gpu-A6000
```

What differs from Linux:

* **Rendering needs no display.** pvbatch over SSH, with no desktop session,
  gets the GPU (WGL, OpenGL 4.5 on render-01's RTX A6000), so there is no
  Xvfb step for VisIt ex11.
* **MPI is MS-MPI's `mpiexec -n N`** (`--launcher mpiexec`, chosen by `auto`
  on Windows when `MSMPI_BIN` names it).
* **Measurement sources have their own scopes**, so a Windows figure is never
  compared with a Linux one: memory is the process tree's working set
  (`memory_measurement_scope: child-tree-working-set`), I/O counts every read
  and write call (`io_scope: child-tree-windows-io`), and CPU package and
  DRAM energy come from the Windows Energy Meter counters
  (`rapl_source: windows_energy_meter`). There is no load average.
* **SSH sessions end their child processes when they close.** A long job
  started over SSH must stay attached, or be started through WMI
  (`Invoke-CimMethod Win32_Process Create`).

---

## 5. Ibex

`glogin.ibex.kaust.edu.sa`. Clone into `/ibex/scratch/<username>/`.

Node sizes vary and a job with no `--constraint` has to fit the smallest:
CPU nodes run 40 cores (Skylake, Cascade Lake, the bulk of them) to 128
(Rome) and 192 (Turin). GPU nodes are tighter, because Ibex pins two cores
per node for the WekaIO filesystem, so a 32-core Skylake host with V100 or
GTX-1080Ti GPUs allocates 30.

`MODULES.sh` reads the site's current default ParaView and loads the matching
`-gnu-egl` or `-gnu-mesa` variant. Do not `module load paraview` yourself
first; it is not merely redundant, `MODULES.sh` unloads it again to read the
version number.

### Ibex, CPU

```bash
cd /ibex/scratch/$USER/Visualization_Vignettes
srun --cpus-per-task=12 --ntasks=1 --time=00:40:00 --mem=100G --pty /bin/bash

source ParaView_Vignettes/MODULES.sh              # mesa variant
source $SCRATCH/testing_paraview_env/bin/activate
cd Testing
python3 prepare_machine.py --check
python test_suite.py ../ --test_type ParaView --paraview_version <version> \
  --machine_name ibex-cpu --machine ibex --launcher mpirun \
  --image-tolerance 0.0075 --non_gpu_machine \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

```bash
source VisIt_Vignettes/MODULES.sh                 # visit/3.5.0 on both Ibex and Shaheen
source $SCRATCH/testing_visit_env/bin/activate
python test_suite.py ../ --test_type VisIt --visit_version 3.5.0 \
  --machine_name ibex-cpu --machine ibex --launcher mpirun \
  --image-tolerance 0.0075 \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

`--paraview_version <version>` must match what `MODULES.sh` actually loaded.
It prints it, and it is also in `$VV_PARAVIEW_MODULE`.

No `--non_gpu_machine` on the VisIt line. VisIt does not lean on the GPU the
way ParaView does, and its ex08 demands a hardware context only when given
`--hw-accel`, which the submission scripts add for a GPU queue and this does
not. Passing the flag would downgrade a real ex08 failure to a warning.

### Ibex, GPU

```bash
# --constraint names the GPU, and for the A100 the node kind too (below):
# "a100&cpu_amd_epyc_7713" for ibex-egl-a100
srun --gres=gpu:1 --constraint=<gpu> --cpus-per-task=12 --ntasks=1 \
     --time=00:40:00 --mem=90G --pty /bin/bash

source ParaView_Vignettes/MODULES.sh egl          # note the argument
source $SCRATCH/testing_paraview_env/bin/activate
cd Testing
python test_suite.py ../ --test_type ParaView --paraview_version <version> \
  --machine_name ibex-egl-<gpu> --machine ibex --launcher mpirun \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

Name the machine after the GPU, continuing the convention already in the
history: `ibex-egl-a100`, `ibex-egl-v100`, `ibex-egl-p100`,
`ibex-egl-p6000`, `ibex-egl-rtx2080ti`, `ibex-egl-gtx1080ti`. Those are all
the GPU types Ibex has (checked with `sinfo -N -o "%G %T"` on 26 Oct 2026),
and all but the P6000 were recorded that day: Ibex's two P6000 nodes have been
`DOWN+DRAIN` with the admin reason "ZHARDWARE relocate" since 22 Oct 2026, so
that configuration cannot be run until they return, if they do. The P6000 and,
since 28 Dec 2026, the RTX 2080 Ti are retired from the suite
(`Testing/retired_configurations.json`): do not submit them. Pin the GPU you
mean with a constraint, or you will not know which one you measured:

```bash
srun --gres=gpu:1 --constraint=a100 ...                              # a look around
srun --gres=gpu:1 --constraint="a100&cpu_amd_epyc_7713" ...         # ParaView, ibex-egl-a100
srun --gres=gpu:1 --constraint="a100&cpu_amd_epyc_7713p" ...        # VisIt, ibex-gpu
```

**Pin the node kind too, not only the GPU, for a recorded run.** One GPU type
can sit in different kinds of node, and they time differently. Ibex's A100s
come in three kinds (`sinfo`, 24 Nov 2026):

| Kind | Nodes | CPU | Slurm feature |
| :--- | :--- | :--- | :--- |
| 4 GPUs, AMD | `gpu101`, `gpu108`, `gpu109`, `gpu201`, `gpu202`, `gpu203` | one EPYC 7713P | `cpu_amd_epyc_7713p` |
| 8 GPUs, AMD | `gpu102`, `gpu110` | two EPYC 7713 | `cpu_amd_epyc_7713` |
| 4 GPUs, Intel | `gpu510-02` | Xeon Gold 6142 | `cpu_intel_gold_6142` |

VisIt on an 8-GPU node took 3 to 4 s longer per short vignette, with twice
the CPU time, than on a 4-GPU node (23 and 24 Nov 2026). A configuration that
mixes the two shows that as a regression. So each configuration keeps one
kind: `ibex-gpu` (VisIt) the 4-GPU nodes, `ibex-egl-a100` (ParaView) the
8-GPU nodes, where its recent history is. Ask for the GPU and the CPU
feature together: `--constraint="a100&cpu_amd_epyc_7713p"` for `ibex-gpu`,
`--constraint="a100&cpu_amd_epyc_7713"` for `ibex-egl-a100`. The histories
before this rule are mixed: `ibex-egl-a100` ran on the 4-GPU nodes until
14 Nov 2026 and on the 8-GPU nodes from 15 Nov; `ibex-gpu` ran on a 4-GPU
node on 15 Nov and on an 8-GPU node for the 18 Nov backfill of VisIt 3.4.2.
Check the record's
`machine_info.node` and `cpu_model` against the configuration's history before
reading a change in time. When a node kind retires, give its successor a new
configuration name rather than mixing kinds in one history (list the features
with `sinfo -N -o "%N %f %G"`).

The other GPU types were checked the same way on 29 Nov 2026 (`sinfo`, and
`machine_info.node` and `cpu_model` in the ParaView 6.2.1 records). Two of
them span node kinds that time differently and are pinned to the kind of
their 23 Nov record; the P100 comes in one kind and needs only the GPU (so did
the RTX 2080 Ti, now retired):

| Configuration | GPU nodes by kind (Slurm feature) | Constraint for a recorded run |
| :--- | :--- | :--- |
| `ibex-egl-v100` | 16 with 3 or 4 GPUs (`cpu_intel_gold_6142`), 81 with 8 GPUs (`cpu_intel_platinum_8260`), 1 `cpu_intel_gold_6248` | `--constraint="v100&cpu_intel_gold_6142"` |
| `ibex-egl-gtx1080ti` | 11 with 3 or 4 GPUs (`cpu_intel_e5_2699_v3`), 8 with 8 GPUs (`cpu_intel_gold_6142`) | `--constraint="gtx1080ti&cpu_intel_e5_2699_v3"` |
| `ibex-egl-p100` | 10, all `cpu_intel_e5_2699_v3` | `--constraint=p100` |
| `ibex-egl-rtx2080ti` | 4, all `cpu_intel_gold_6142` | none: retired 28 Dec 2026, do not submit |

On the GTX 1080 Ti the Gold 6142 node ran the long vignettes 7 to 15% faster
than the E5-2699 v3 node (ex04 72.8 s against 85.2 s), even though it ran on
the earlier dates. On the V100 the Gold 6142 node was 8 to 14% faster than
the Platinum 8260 nodes on ex02 to ex04, though not on ex06; part of that may be the date (the P100, on one node
kind throughout, was about 11% faster on 23 Nov than on 13 to 15 Nov), but a
mixed history would hide it either way. Both histories are mixed before
29 Nov: `ibex-egl-v100` ran on Platinum 8260 nodes from 13 to 17 Nov and on
Gold 6142 on 23 Nov; `ibex-egl-gtx1080ti` on Gold 6142 from 13 to 15 Nov and
on E5-2699 v3 from 17 Nov.

VisIt on a GPU node records `ibex-gpu`, with `--hw-accel` passed to the
vignettes so ex08 demands a hardware offscreen context (the others ignore it),
at the default image tolerance. Use 8 ranks (8 tasks of 2 CPUs fits an A100's
16): ex06's VisIt baseline is blessed at 8 and the vignette disables its own
image gate at any other rank count. Its images are judged against `ibex-cpu`'s
per-machine baselines (`--baseline-machine ibex-cpu`, which the script adds):
VisIt draws ex06 on an Ibex GPU node bit for bit as on a CPU node (15 Nov
2026), where the workstation's shared baseline differs over 35% of the frame,
so one Ibex VisIt baseline serves both. Add `EXTRA="--run-id ibex-gpu-<date> --repeat 3"` for
the one recorded run (section 9):

```bash
sbatch --gres=gpu:1 --constraint="a100&cpu_amd_epyc_7713p" --ntasks=8 --cpus-per-task=2 \
  --mem=90G --export=ALL,VARIANT=gpu ibex_visit_suite.sbat
```

The VisIt suite reads two fixtures that pvbatch builds (`data/topologies`, the
XML time series), so run the ParaView suite in that clone first, or copy them
from a clone that did.

No `--image-tolerance` here and no `--non_gpu_machine`: a GPU run should match
GPU-blessed baselines at the default 0.001, and ex08 asserting hardware is
exactly what you want to hear about.

### The whole suite as one batch job (25 Oct 2026)

`Testing/ibex_pv_suite.sbat` and `Testing/ibex_visit_suite.sbat`, submitted from
`Testing/`, with the same `TESTS`, `RANKS` and `EXTRA` knobs as the Shaheen ones
(default `--no-metrics`; `EXTRA="--run-id ibex-cpu-<date> --repeat 3"` for the one recorded
run). GPU: `sbatch --gres=gpu:1 --constraint="a100&cpu_amd_epyc_7713" --ntasks=4 --cpus-per-task=4
--export=ALL,VARIANT=egl,GPU=a100 ibex_pv_suite.sbat`. Never pass `--partition`
for a GPU job (Ibex refuses it) and stay within the per-GPU CPU limit (16 on
A100, 6 on V100). Account `pi-ghanis`.

They expect `$VV_IBEX_SW` (default `/ibex/scratch/$USER/hpcsaudi`) to hold
`venvs/vv` and `sw/pv-site`. Fetch ex06's data once per clone (`cd data && bash
fetchData.sh`, 4.5 GB from the download server, 5.7 GB unpacked) or ex06 is
skipped and the record is one vignette short. A job that runs
ex06 needs `--mem=90G`: ex06 peaked at 54 to 57 GiB in the 13 Nov 2026
records, and was OOM-killed at the 32 GB that suits the others. Ask for
no more than 90G on a GPU: it is Ibex's per-GPU ceiling on a V100, and 100G
draws a warning there. `ibex_pv_suite.sbat` asks for 90G already. And **never run two suites at once
in one clone**: they share `data/` and every `Testing/` output directory, so
three concurrent GPU records all lost ex03 ("Contour array is null", missing
frames) while one job regenerated the time series another was reading. Chain
them with `--dependency=afterany:<jobid>`. Build both like this, and note the two traps:

```bash
module load python/3.11.0
python3 -m venv /ibex/scratch/$USER/hpcsaudi/venvs/vv
# The python module sets PYTHONPATH to its own site-packages, which already has
# pandas; pip then reports "already satisfied" and installs nothing into the venv.
env -u PYTHONPATH /ibex/scratch/$USER/hpcsaudi/venvs/vv/bin/python -m pip install pandas numpy pillow matplotlib psutil scipy
# numpy for ParaView's own python 3.12 (the module ships none), as on Shaheen:
pip download -d /tmp/wh --only-binary=:all: --python-version 3.12 --platform manylinux2014_x86_64 numpy
mkdir -p /ibex/scratch/$USER/hpcsaudi/sw/pv-site && cd $_ && python3 -m zipfile -e /tmp/wh/numpy-*.whl .
```

What the job scripts work around, so you do not rediscover it:

* **A batch shell has no `module` function.** `#!/bin/bash -l` is not enough on
  Ibex; the scripts `source /usr/share/Modules/init/bash`.
* **CPU nodes default to the `/sw/rl9c` module tree**, whose `paraview/6.0.1`
  entry requires `openmpi/4.1.4/gnu11.2.1-cuda11.8`, which exists only in the GPU
  tree `/sw/rl9g`. All of `/sw` is mounted everywhere, so the scripts `module
  use` the GPU tree first and everything resolves.
* **The site's ParaView 6.0.1 build segfaults in interpreter teardown after
  every script**, render window or not. The data generators and every
  single-rank vignette now end with `os._exit()`, and `run_tests.py` runs one
  rank without `mpirun` (mpirun reports an `os._exit` as "exiting improperly"
  and returns 1 over a passed vignette). Multi-rank runs still fall off the end
  of the script to release their satellites; on this build that path is untested.
* **Its AMR reader reads one level by default.** ex09 now sets
  `DefaultNumberOfLevels = 0` so every build reads all 605 cells.
* **ex09 never merges the AMR hierarchy any more.** Kitware's builds let
  MergeBlocks flatten a vtkOverlappingAMR (842 points after point merging,
  scalar max 0.333); Ibex's site build refuses it and the old "merge, else
  fall back" rule then contoured the composite directly (986 points, 0.4145),
  so the numeric baseline depended on the build. The AMR now goes to Contour
  unmerged on every build and the baseline is the unmerged numbers (re-blessed
  25 Oct 2026).
* `VisIt_Vignettes/MODULES.sh` loads `visit/3.5.0` from
  `/sw/vis2/ibex-rl9-gpu.2026.11/modules` (12 Nov 2026), the build the
  baselines were blessed with.
* **Ibex compute nodes have no Xvfb**, so ex11 (the one vignette that needs a
  display) is skipped by the batch suites. The login node has `/usr/bin/Xvfb`;
  run ex11 there for a record, with the same `--run-id` and `--launcher none`.
  It is a two-minute, one-process job, which is all a login node should
  carry. Start Xvfb yourself, before loading any module, rather than through
  `Scripts/run_with_display.sh`: with ParaView 6.2.1 loaded, Xvfb segfaults
  while loading its GLX extension (12 Nov 2026), because the module's
  libraries are on the library path. Give it a private cookie, since the
  login node is shared and without `-auth` any local account could connect
  to the display:

  ```bash
  export XAUTHORITY="$(mktemp)" DISPLAY=:<n>
  xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
  Xvfb "$DISPLAY" -auth "$XAUTHORITY" -screen 0 1280x1280x24 -nolisten tcp &
  XVFB_PID=$!
  # then the modules, the venv, and from Testing/. The token says which job's
  # report ex11 belongs to, so take it from that job's own log, not from the
  # report on disk, which a later job may have written. Without it, the call
  # stops before it runs ex11:
  #   export VV_SUMMARY_RUN=$(sed -n 's/^  summary_run: //p' vv-pv-suite.<jobid>.out | tail -n 1)
  #   python -E test_suite.py ../ --test_type ParaView ... --test_number 11 --no-offscreen --merge-summary
  kill "$XVFB_PID"; rm -f "$XAUTHORITY"
  ```

  VisIt 3.5.0's ex11 runs the same way, with the VisIt job's log
  (`vv-visit-suite.<jobid>.out`) and `--test_type VisIt`, without
  `--no-offscreen`.

### Submission scripts instead of an interactive session

Every vignette carries `ex##_ibex_runScript.sbat`. The `RUN CONFIGURATION`
block near the top is the only part you normally edit.

```bash
sbatch ex01_pvScreenshot/ex01_ibex_runScript.sbat
```

---

## 6. Shaheen III, CPU (`workq`)

`shaheen.hpc.kaust.edu.sa`. Clone into `/scratch/<username>/`.

A `workq` node is a dual AMD EPYC 9654: **192 cores, 384 GB**, allocated
exclusively. `ntasks-per-node x cpus-per-task` must come to 192 or less or
`sbatch` refuses the job. There are no GPUs on `workq`, so the ParaView
module must be the `-mesa` variant; an `-egl` module there finds no device,
falls back to llvmpipe, and renders correctly at a hundredth of the speed
while claiming otherwise.

Setup, once:

```bash
cd /scratch/$USER
git clone https://github.com/jameskress/Visualization_Vignettes.git
cd Visualization_Vignettes
git checkout regressionTestingUpdates

cd data && bash fetchData.sh && cd ..      # only if you want ex06

module avail python && module load python/<newer>    # NOT the 3.6.15 default
export PIP_CACHE_DIR=$SCRATCH_IOPS/sw/cache/pip   # home is not for work; pip caches ~1 GB per install
python3 -m venv $SCRATCH_IOPS/sw/testing_paraview_env   # iops: the small NVMe, fast for python imports
source $SCRATCH/testing_paraview_env/bin/activate
pip install pandas numpy pillow matplotlib psutil
deactivate

source ParaView_Vignettes/MODULES.sh mesa  # paraview/6.2.1-mesa (see below)
python3 Testing/prepare_machine.py
python3 Testing/prepare_machine.py --check # expect 0, or 3 without ex06 data
```

Run:

```bash
module load python/3.10.13                 # the same python the venv was built with
source ParaView_Vignettes/MODULES.sh mesa
unset PYTHONPATH                           # see below
source $SCRATCH_IOPS/sw/testing_paraview_env/bin/activate   # AFTER the modules, so its python wins
srun --nodes=1 --ntasks=8 --cpus-per-task=24 -p workq --time=00:40:00 \
     --mem=200G -A <account> --pty /bin/bash
cd Testing
python test_suite.py ../ --test_type ParaView --paraview_version 6.2.1 \
  --machine_name shaheen3-cpu --machine shaheen --launcher srun \
  --image-tolerance 0.0075 --non_gpu_machine \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

```bash
source VisIt_Vignettes/MODULES.sh          # visit/3.5.0 (see below)
source $SCRATCH_IOPS/sw/testing_visit_env/bin/activate
python3 Testing/prepare_machine.py --tool VisIt
python test_suite.py ../ --test_type VisIt --visit_version 3.5.0 \
  --machine_name shaheen3-cpu --machine shaheen --launcher srun \
  --nodes 1 --ranks 8 --image-tolerance 0.0075 \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

`VisIt_Vignettes/MODULES.sh` loads `visit/3.5.0` from
`/sw/vis2/shaheen3.2026.11/modules` (12 Nov 2026), the build the Shaheen
baselines were blessed with, although the site default is still 3.4.2
until the release.

`--tool VisIt` cannot build two fixtures the VisIt suite reads:
`data/topologies` (ex09) and the XML time series (ex05, ex12). Both need
`pvbatch`, so in a clone that has not run the ParaView suite, first run
`python3 Testing/prepare_machine.py --tool ParaView` with the ParaView
module loaded. Otherwise the suite's preflight refuses to start and names
that command. The selection (`--test_number`) limits these two checks to
the vignettes that read them, in the run's `--data-dir` if one is given;
the ex11 session is checked whatever is selected. The batch scripts leave
the two data checks to the preflight (`prepare_machine.py
--skip-data-checks`).

As a batch job, which also runs ex11 under Xvfb afterwards (the compute nodes
have it): `Testing/shaheen_visit_suite.sbat`, submitted from `Testing/`, with
the same `TESTS`, `RANKS` (default 8, the rank count ex06 is blessed at) and
`EXTRA` knobs as the ParaView one. Inside the allocation the engine starts
as a job step (`-l srun -nn 1 -np 8`), which the harness arranges itself.

First VisIt run on Shaheen (21 Oct 2026): 11 of 13 clean. ex06's image
differs from the workstation baseline by renderer (Mesa volume rendering),
so it has its own baseline in `Testing/Baseline/shaheen3-cpu/` like the
ParaView one. ex08 recorded "engine launched" and "engine is parallel" as
metrics, which are launch facts and are now notes; its shared numeric
baseline was re-blessed on the workstation.

**Order and `PYTHONPATH` matter on Shaheen** (found 21 Oct 2026). The
`paraview/6.2.1-mesa` module (and 6.1.0 before it) prepends ParaView's own
`lib/python3.12` and its `site-packages` to `PYTHONPATH`. Any other python then imports ParaView's 3.12
standard library and dies with `AssertionError: SRE module mismatch` on the
first `import re`. `pvbatch` does not need that variable, so unset it after
`MODULES.sh`. The module also prepends ParaView's `bin`, which carries a
`python3`, so activate the venv after the modules or `python` is ParaView's.
And check the venv really holds the packages: a venv built on 2 Oct had none,
and only looked fine because the `python/3.10.13` module's own `site-packages`
was on `PYTHONPATH` at the time.

**Shaheen's ParaView has no numpy.** `paraview/6.1.0-mesa` and 6.2.1 ship without it, so
Python Annotation renders the literal text "(error)" and ex05's frames fail the
image gate at 2 to 4% (21 Oct 2026). Give ParaView's own python a user-site
copy, built for its interpreter (3.12), on the iops disk:

```bash
pip download -d /tmp/wh --only-binary=:all: --python-version 3.12 \
    --platform manylinux2014_x86_64 numpy
mkdir -p $SCRATCH_IOPS/sw/pv-site && cd $SCRATCH_IOPS/sw/pv-site && \
    python3 -m zipfile -e /tmp/wh/numpy-*.whl .
PYTHONPATH=$SCRATCH_IOPS/sw/pv-site:$PYTHONPATH pvpython -c "import numpy; print(numpy.__file__)"
```

That `PYTHONPATH` is for `pvbatch` only. Run the harness as `python -E
test_suite.py ...` so the venv python ignores the variable, and the children
inherit it. `Testing/shaheen_pv_suite.sbat` does all of this; submit it from
`Testing/` with `TESTS="5 6"` for a subset and `EXTRA="--run-id ..."` for the
one recorded run (default `--no-metrics`). Ask KSL to add numpy to the module;
until then the user site is the fix.

**The Shaheen suites stage each vignette on the node's `/tmp`** (`--stage-dir`,
#267), so writing to `/scratch` never enters a measurement. Each vignette runs
from a copy of its directory there, and what it writes is copied back to the
clone after it finishes. A staged run's records say `output_staged`; a
machine's staged and unstaged runs are never compared with each other. What
can be left over, and what to do:

- `STAGING: kept ...` in a vignette's output: some files did not copy back
  (quota, an unreadable directory, a run that had to be killed, or one whose
  `srun` or `mpirun` was cut off, by the timeout or the OOM killer, while its
  ranks may still have been writing). That
  vignette failed, was not blessed and added nothing to the history; the
  files are on the node's `/tmp` only for the rest of the job. Nothing is
  compared, and the last run's comparison files are removed, so there is no
  image verdict for it: `staging_error` in its `run_result.json` says why. The
  clone's `output/` for it was emptied when the run started.
- `vv-stage-kept-<job>/` beside the clone (not in it): the job ended with
  files still on the stage, copied here before the node's `/tmp` went. What the
  run left running is stopped first. Each
  `vv-run-*/<suite>/<vignette>/` holds that vignette's run. Rerun the
  vignette rather than copying files back by hand: a run that was killed or
  failed to copy back is not a measurement. Delete the directory when done.
  The end of the job's log says when this copy failed or may be partial; what
  it lacks went with the node's `/tmp`. With `VV_STAGE_DIR` set there is no
  such copy: the stage stays in that directory, and is yours to collect and
  remove.
- A `*.vv-copy` file in the clone: a copy back cut off by the node going
  away. Delete it; the vignette's run did not finish copying.
- `"interrupted"` in a vignette's `run_result.json`: the suite was stopped
  during that vignette. It counts as failed, so an older result in the file
  is never read as this run's.
  A suite call that is stopped writes no summary report. Stopped in the job's
  first call, the report in `Testing/` is still an earlier run's (a VisIt
  report's `summary_run` says which), and an ex11 call with `--merge-summary`
  for the stopped run is refused. Stopped later, the report is this run's and
  lists ex11 as not run.

`scancel` and the time limit stop the running vignette and copy its files
back first (the scripts get the time limit's SIGTERM 3 minutes early). Nothing
is copied back, and the stage is kept (in `vv-stage-kept-<jobid>/`), when
something of the run may still be writing: its processes had to be killed with
SIGKILL, its `srun` or `mpirun` did not end by itself, or a process of it is
still there. A stopped or timed-out VisIt run with a compute engine always ends
that way, because `visit` dies of the signal without waiting for its engine. The
suite refuses `--stage-dir` when the vignette could run on another node than
the stage's: outside the batch script or an `srun` step, in a job with
more than one node, or with `mpirun` on more than one rank in a job with more
than one node (mpirun takes its hosts from the job). The launcher is the one the
runner picks: `--launcher auto` on a pre/post GPU node with one rank runs
`pvbatch` directly, so it needs no allocation. A `--machine` that is not `local`
is always taken to go through Slurm. A staging failure fails that
vignette only, and nothing compares, blesses or records it; the last run's
comparison files go, so none is read as this run's. The code before #267 reads
staged records but does not tell them from unstaged ones: if #267 is ever
reverted, take the staged records out of the histories with it.

**pvbatch's stdout is lost on this build unless the vignette prints through
`sys.__stdout__`.** ParaView's capture helper only hands text to the real
stdout at interpreter finalisation, which `exit_vignette()` skips, so every
text gate failed on an empty `output.log` (21 Oct 2026). `VignetteContext`
now switches to the real streams for ParaView vignettes; anything else run
under `pvbatch` on Shaheen must do the same or redirect nothing and expect
no output.

**More than one rank: the vignette must end by falling off its script.**
pvbatch runs the script on rank 0 only; the satellites wait for rank 0's
normal shutdown. `os._exit()` and `sys.exit()` on rank 0 both leave them
waiting until the walltime (a 2-rank cone on Shaheen, 21 Oct 2026: rank 0
"done", rank 1 killed at the step's timeout; ex07 at 4, 8 and 16 ranks sat
for 30 minutes the same way). `exit_vignette()` now returns on a clean
verdict and keeps `os._exit()` for failures, and every `srun` launch carries
`--kill-on-bad-exit=1` so a failing rank 0 takes the satellites with it.
With that, ex07 at 16 ranks on 4 nodes ends in 5.5 s.

**The image gate ignores one-to-four-level pixel noise.** `verify.py`'s
`CHANNEL_NOISE_FLOOR` is 12 (summed RGB). Shaheen's llvmpipe differs from the
GPU baselines by that much on a few percent of shaded pixels, which failed
ex05 five frames out of five at a floor of 1; real changes are 60+ levels.

**ex06's QRAIN limits are fixed.** In VisIt's ex06 session the rain water
(QRAIN) Pseudocolor has its minimum and maximum set to 0.00045 and
0.0172946. In ActualData mode VisIt takes the legend and colour range from
the outer surface it draws, after its face list and clean up step, not
from all points. Since VisIt 3.5.0 (commit 2e11202063, #20527) that clean
up always runs, so after the Isovolume the range is the surface maximum,
0.01066, while the real maximum (Query Max) is 0.0173, inside the cloud.
VisIt 3.4.2 left the interior points in and reached 0.0173 by chance.
Fixed limits give the same colours in every version, match ParaView's
ex06 (which colours QRAIN up to 0.0172946). VisIt 3.5.0 also changes the
terrain shading and the legend text layout, 4.9% of ex06's frame on
Shaheen (the QRAIN limits are 0.06% of that), so ex06's Shaheen baselines
(`shaheen3-cpu`, `shaheen3-ppn`) and its new Ibex baseline (`ibex-cpu`)
were blessed with VisIt 3.5.0 and these limits on 12 Nov 2026, and
`MODULES.sh` loads 3.5.0 on both clusters. VisIt 3.4.2 no longer passes
them. The shared baseline, which the workstation uses, is still from VisIt
3.4: VisIt 3.5.0 matches it on the workstation's GPU, so it was not
re-blessed.

**Mesa's 3D texture limit is 2048.** ex06's volumes vanished (56% of the frame
different) because llvmpipe refuses a 2240-wide volume texture. ex06 now
resamples at 2048 on every machine, and its baseline was re-blessed on the
workstation on 21 Oct 2026. Its image gate cannot pass against the shared
baseline on another machine: the Surface LIC noise pattern is different on
every renderer. So Shaheen has its own image baseline for ex06 in
`Testing/Baseline/shaheen3-cpu/`, blessed after looking at the frame (clouds
and rain present, terrain and arrows in place):

```bash
TESTS="6" EXTRA="--no-metrics --bless --machine-baselines" sbatch shaheen_pv_suite.sbat
```

The machine directory is used automatically once it exists; every other
image is still judged against the shared baseline. The shared set belongs
to the workstation (`KW61316.kaust.edu.sa`), which is the only host that
blesses it; `--bless` from a cluster is refused unless `--bless-shared` is
given on purpose.

Both suites share `shaheen3-cpu`: it names a machine and a rendering
configuration, never a tool version. The tool version lives inside each
record, and that file has carried both since 2024.

ex11 needs a display. If the `Xvfb` binary is on the compute nodes, wrap it in
`Scripts/run_with_display.sh` as in section 4. The wrapper does not need
`xauth`, which is what `xvfb-run` fails on. If `Xvfb` is absent, leave ex11 to
the workstation and CI and say so in the run notes rather than recording a
failure.

Or submit per vignette, which is what the `.sbat` scripts are for. Set your
account in each first:

```bash
cd ParaView_Vignettes/ex01_pvScreenshot
vim ex01_shaheen_runScript.sbat          # #SBATCH --account=k##
sbatch ex01_shaheen_runScript.sbat       # from inside the vignette directory
```

Submit from inside the vignette directory. Slurm runs a copy of the script
from its spool, so the script finds `../MODULES.sh` through the submit
directory, not through its own path (fixed 21 Oct 2026; before that every
`.sbat` failed under `sbatch` with "pvbatch not found").

`test_suite.py ... --submit` submits these scripts for you, and
`--generate-metrics` compares the results once the jobs have ended. A vignette
whose job is still in the queue is not submitted or run again; `Testing/README.md`
("One run of a vignette at a time") says how to get past a job that is gone.

---

## 7. Shaheen III, GPU (`ppn`)

The `ppn` partition has the GPUs: NVIDIA L40 (46 GB, driver 580), one or two
per node on four AMD EPYC 9534 nodes (`ppn13` to `ppn16`, sizes in the table
below; 25 Oct and 29 Nov 2026). The partition also holds GPU-less highmem
nodes with 3 TB (`ppn9` to `ppn12`), so always ask for `--gres=gpu:1`. No special
Unix group is needed: the account that runs these jobs is not in `video`, which
the suite README used to require (checked 6 Dec 2026).

As batch jobs: `Testing/shaheen_ppn_pv_suite.sbat` (EGL module, `--gres=gpu:1`,
machine `shaheen3-ppn-gpu-L40`, GPU baselines at the default tolerance) and
`Testing/shaheen_ppn_visit_suite.sbat` (machine `shaheen3-ppn`, also `--gres=gpu:1`
since 29 Nov 2026: before that it ran on the highmem nodes `ppn1`, then `ppn9`
to `ppn11`, so read its history across that date as a change of node, not of
VisIt), submitted
from `Testing/` with the same `TESTS`, `RANKS` and `EXTRA` knobs as the workq
ones. Run `TESTS="8"` first, for the reason below.

The ParaView script sets `ROMIO_FSTYPE_FORCE=ufs:` when that is unset or empty,
and keeps any other value. Cray MPICH's MPI-IO cannot open files on the `/tmp`
of these nodes (XFS) without it, and ex13 then renders zeros. Set it yourself if
you run ParaView there with `--stage-dir /tmp`.

```bash
source ParaView_Vignettes/MODULES.sh egl     # paraview/6.2.1-egl
source $SCRATCH/testing_paraview_env/bin/activate
srun --nodes=1 --ntasks=4 --cpus-per-task=16 -p ppn --time=00:40:00 \
     --mem=200G -A <account> --pty /bin/bash
cd Testing
python3 prepare_machine.py --check
python test_suite.py ../ --test_type ParaView --paraview_version 6.2.1 \
  --machine_name shaheen3-ppn-gpu-L40 --machine shaheen --launcher srun \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

```bash
source VisIt_Vignettes/MODULES.sh
source $SCRATCH/testing_visit_env/bin/activate
python test_suite.py ../ --test_type VisIt --visit_version 3.5.0 \
  --machine_name shaheen3-ppn --machine shaheen --launcher srun \
  --nodes 1 --ranks 8 --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

Three machine names already exist in the history for Shaheen and they mean
different things. Keep using them: `shaheen3-cpu` for `workq`,
`shaheen3-mesa-ppn` for a `ppn` node deliberately running the Mesa module,
and `shaheen3-ppn-gpu-L40` for `ppn` with the GPU actually in use. The middle
one exists to separate "this node has a GPU" from "this run used it".

Run **ex08 first** on any GPU configuration. It exists to prove the backend
is what you asked for, and it takes seconds:

```bash
python test_suite.py ../ --test_type ParaView --paraview_version 6.2.1 \
  --machine_name shaheen3-ppn-gpu-L40 --test_number 8 --no-metrics
```

A pass means the rest of the run measured a GPU. A failure means everything
after it would have been llvmpipe wearing a GPU label, which is the one
result worse than no result.

**Pin the node for a recorded run.** `ppn` defines no CPU features, and each
of its four GPU nodes is a kind of its own (`sinfo` and `scontrol`, 29 Nov
2026), so the pin is a node name:

| Node | CPUs | GPUs | Memory |
| :--- | :--- | :--- | :--- |
| `ppn13` | 256 (2 x 64 cores) | 1 | 768 GB |
| `ppn14` | 224 (2 x 56 cores) | 2 | 768 GB |
| `ppn15` | 256 (2 x 64 cores) | 1 | 384 GB |
| `ppn16` | 256 (2 x 64 cores) | 2 | 384 GB |

Mesa renders on the CPU, and `shaheen3-mesa-ppn` ran 5 to 68% slower on
`ppn14` than on `ppn13`; `shaheen3-ppn-gpu-L40` matched within 4% on the long
vignettes but was up to 27% slower on the short ones on `ppn14`. Each
configuration keeps the node of its recent history for a recorded run
(debugging and `--no-metrics` runs can take any GPU node):

| Configuration | Node selection |
| :--- | :--- |
| `shaheen3-ppn-gpu-L40` | `--nodelist=ppn14` |
| `shaheen3-mesa-ppn` | `--nodelist=ppn14` |
| `shaheen3-ppn` (VisIt) | `--nodelist=ppn13` |

`shaheen3-ppn` has no GPU-node history yet (it ran on the highmem nodes until
29 Nov); `ppn13` is the GPU node closest to those (2 x 64 cores, the larger
memory). A pin to one node waits when that node is busy or down; that is
the price of a history that compares, and there is no second node of the
same kind to fall back on. If the node is gone for good, start a new history
rather than mixing nodes.

---

## 8. Air-gapped machines

Nothing in the harness or the vignettes touches the network at run time. They
were checked for `urllib`, `requests`, `curl` and `wget`; there are none. All
the network steps happen on a connected machine and get copied.

**Do not copy a virtual environment.** It hard-codes its own absolute path in
`bin/activate` and in every console script's shebang, so one built at
`/home/you/env` does not work at `/scratch/you/env`, and one built against a
different interpreter does not work at all. It half-works, which is worse
than failing.

Copy wheels instead and build the venv on the target.

### Getting the repository across without GitHub

Login nodes lose outbound access often enough that this is worth knowing
before you need it, and it is also the answer when `git pull` on the cluster
hangs or returns a proxy error. A bundle is a single file holding real git
history, so the clone on the target stays a clone, with branches and the
ability to fetch again later.

On a connected machine:

```bash
cd Visualization_Vignettes
git bundle create /tmp/vignettes.bundle --all
scp /tmp/vignettes.bundle <target>:/scratch/$USER/
```

On the target, first time:

```bash
cd /scratch/$USER
git clone /scratch/$USER/vignettes.bundle Visualization_Vignettes
cd Visualization_Vignettes
git checkout regressionTestingUpdates
```

On the target, updating an existing clone:

```bash
cd /scratch/$USER/Visualization_Vignettes
git fetch /scratch/$USER/vignettes.bundle 'refs/heads/*:refs/remotes/bundle/*'
git log --oneline HEAD..bundle/regressionTestingUpdates   # look before you leap
git merge --ff-only bundle/regressionTestingUpdates
```

`git bundle verify /scratch/$USER/vignettes.bundle` on the target says whether
the file arrived intact and which commits it expects to already be present.
A bundle made with `--all` expects none, so it always applies.

**Before building one, make sure the commits you want are actually in it.**
`--all` bundles what the connected machine has, not what GitHub has. If you
committed on the workstation and never pushed, the bundle carries it and
GitHub does not; if you pushed from somewhere else, the bundle misses it.
`git log --oneline origin/<branch>..HEAD` on the connected machine tells you
which way round you are.


### On a connected machine

Match the Python version of the **target's** venv interpreter, not this one:

```bash
cd Visualization_Vignettes/Testing
./make_offline_bundle.sh --python-version 3.11 --platform manylinux2014_x86_64
```

It refuses to run under Python older than 3.9 without an explicit
`--python-version`, because that silently produces 2020-era pandas and
matplotlib. Roughly 15 wheels and 52 MB. Check the target first:

```bash
# on the target, after loading whatever python module you will use
python3 --version
```

### Data

`fetchData.sh` downloads 4.3 GB and extracts 5.7 GB. Run it on the connected
machine and copy the **extracted** files, not the archive:

```bash
cd Visualization_Vignettes/data && bash fetchData.sh
rsync -a --exclude 'KAUST_Visualization_Vignettes_Large_Data.zip' \
  data/ <target>:/scratch/$USER/Visualization_Vignettes/data/
```

| Path | Size | Needed by |
| :--- | ---: | :--- |
| `data/varying_data/` | 19 MB | ex05, ex07, ex10, ex11, ex12, both suites |
| `data/noise.silo` | 11 MB | ex00-ex04, both suites |
| `data/currentRainfall.silo` | 145 MB | **ex06 only** |
| `data/cyclone-…-mb/` + `.vtm` | 5.6 GB | **ex06 only** |

The first two are committed, so a clone already has them.

### On the offline machine

```bash
module load python/<version>
python3 -m venv $SCRATCH/testing_paraview_env
source $SCRATCH/testing_paraview_env/bin/activate
pip install --no-index --find-links=/path/to/offline_bundle/wheelhouse \
    pandas numpy pillow matplotlib psutil
python -c "import pandas, numpy, PIL, matplotlib, psutil; print('deps ok')"
```

`--no-index` is the flag that matters. Without it pip reaches for PyPI, fails
on a timeout, and the error is about the network rather than about a missing
wheel.

**Never copy the generated fixtures.** They are version-locked and
path-locked and none of them announces a mismatch: an AMR hierarchy written
by 6.1.0 opens under 6.0.1 and quietly reads 216 points where 842 were
written, and a VisIt `.session` from the wrong version restores with plots
silently missing. Build them on the target:

```bash
module load paraview
python3 Testing/prepare_machine.py
```

### Shaheen GPU, offline

Same as section 7, with the environment built as above. The order matters:

```bash
# 1. connected machine
./make_offline_bundle.sh --python-version <target's>
cd data && bash fetchData.sh
rsync the repo + offline_bundle + extracted data to /scratch on Shaheen

# 2. Shaheen login node
module load python/<version>
python3 -m venv $SCRATCH/testing_paraview_env
source $SCRATCH/testing_paraview_env/bin/activate
pip install --no-index --find-links=$SCRATCH/offline_bundle/wheelhouse \
    pandas numpy pillow matplotlib psutil
source ParaView_Vignettes/MODULES.sh egl    # paraview/6.2.1-egl
python3 Testing/prepare_machine.py          # builds fixtures with THIS build
python3 Testing/prepare_machine.py --check  # must be 0 or 3

# 3. a ppn allocation with a GPU (without --gres it can land on ppn9-12, no GPU)
srun --nodes=1 --ntasks=4 --cpus-per-task=16 -p ppn --gres=gpu:1 --time=00:40:00 \
     --mem=200G -A <account> --pty /bin/bash
cd Testing
python test_suite.py ../ --test_type ParaView --paraview_version 6.2.1 \
  --machine_name shaheen3-ppn-gpu-L40 --machine shaheen --launcher srun \
  --test_number 8 --no-metrics              # prove the backend first
python test_suite.py ../ --test_type ParaView --paraview_version 6.2.1 \
  --machine_name shaheen3-ppn-gpu-L40 --machine shaheen --launcher srun \
  --test_number 0 1 2 3 4 5 6 7 8 9 10 12 13 14 15 --timeout 1800
```

Generate the fixtures with the same module variant you will run under. They
are keyed on ParaView major.minor, so `-egl` and `-mesa` of the same version
are interchangeable, but 6.0.1 and 6.1.0 are not.

---

## 9. Recording a run

`performance_metrics_<machine>.json` is tracked in git and is the long-term
record. It is not a log of everything you ran.

- **`--no-metrics` on every debugging, blessing and experimenting run.** It
  compares exactly as usual and appends nothing.
- **A run whose summary names `slow storage before` some vignettes is not a
  record of the machine:** the file system was slow when they started
  (`storage_probe_*` in each record). Remove it (`manage_metrics.py
  --remove-run <id>`) and record again later. On Shaheen, record when our
  own sweeps are not writing to `/scratch`: on 30 Nov 2026, with a sweep on
  2045 nodes, a `stat` and `open` there took 220-290 ms (Ibex 0.1 ms) and the
  recorded run was 5 to 15 s slower per vignette.
- **One recorded run per configuration, at the end**, once the code is in the
  state you intend to commit. Tag it with `--run-id` so it can be undone as a
  unit: `--run-id shaheen3-cpu-$(date +%Y-%m-%d)`. Record it with
  `--repeat 3` (in the batch scripts, `EXTRA="--run-id <id> --repeat 3"`):
  a single run on a shared node can be skewed by another job and nothing in
  the record would show it, while three give a median and a spread. It
  triples the job's time, most of it ex06.
- **Record before and after each system maintenance.** The clusters change a
  few times a year (drivers, modules, OS). A recorded run just before and
  just after a maintenance window, same build, isolates what the system
  change did; the records' `machine_info` (kernel, OS, GPU driver,
  governor) and `build.id` show what changed. The full recipe is
  "Maintenance regression run" below.
- **`--machine_name` names a machine and a rendering configuration, never a
  tool version.** Both tool versions belong in the same file; the version is
  recorded inside each record.

Undo a recorded run:

```bash
python3 Testing/manage_metrics.py --list-runs
python3 Testing/manage_metrics.py --remove-run <run-id> -y
```

### Maintenance regression run

The suites as a before-and-after check of a system maintenance, run by the
site's admins (or by us in their window) on an otherwise empty machine. The
point is that nothing changes between the two runs except the system, so the
dashboard shows what the maintenance did.

- **When:** once just before the maintenance starts and once just after it
  ends, with the same clones, the same build (`MODULES.sh` defaults) and the
  same commands.
- **Run ids name the maintenance:** `<configuration>-maint-<YYYY-MM-DD>-before`
  and `-after`, the date being the maintenance's first day, for example
  `ibex-cpu-maint-2026-12-14-before`. They then sort together in
  `manage_metrics.py --list-runs` and on the dashboard.
- **`--repeat 3`**, as for every recorded run.
- **Whole nodes:** add `--exclusive` to the `sbatch` line on Shaheen `ppn`
  and for `ibex-cpu` (the scripts take it from the caller; the default stays
  shared, because Ibex charges the whole node and `ppn` has four GPU
  nodes). Shaheen `workq` jobs always own their node. Ibex refuses
  `--exclusive` for GPU jobs ("exclusive access is not permitted with GPU
  jobs", `sbatch --test-only`, 29 Nov 2026), so `ibex-egl-*` and `ibex-gpu`
  stay shared; their GPU energy is still their own GPU's. For CPU jobs Ibex
  accepts it but prints that it is discouraged, so agree it with the Ibex
  admins (ibex@hpc.kaust.edu.sa) as part of the maintenance. On a whole node
  the node-wide figures describe this run alone; on a shared node they would
  include whoever else was there.
- **One job per configuration**, chained with `--dependency=afterany:` where
  two share a clone, so the runs do not compete with each other.
- **Pin the node kind** each configuration's history ran on, or a change of
  node will read as a change of system. Ibex A100 (section 5):
  `--constraint="a100&cpu_amd_epyc_7713p"` for `ibex-gpu`,
  `--constraint="a100&cpu_amd_epyc_7713"` for `ibex-egl-a100`; the other
  GPU types and the `ppn` nodes as sections 5 and 7 say, and otherwise the
  `machine_info.node` and `cpu_model` of the configuration's last records.
  `ibex-cpu` ran on EPYC 9655 nodes on 15 and 23 Nov 2026
  (`cpu_amd_epyc_9655`); an unconstrained job can land on any of Ibex's CPU
  kinds (a 128-CPU node in a test on 29 Nov).

On Ibex, for example (from each clone's `Testing/`; `M=maint-2026-12-14-before`):

```bash
sbatch --exclusive --constraint=cpu_amd_epyc_9655 \
  --export=ALL,EXTRA="--run-id ibex-cpu-$M --repeat 3" ibex_pv_suite.sbat
sbatch --gres=gpu:1 --constraint="a100&cpu_amd_epyc_7713" --ntasks=4 --cpus-per-task=4 \
  --export=ALL,VARIANT=egl,GPU=a100,EXTRA="--run-id ibex-egl-a100-$M --repeat 3" ibex_pv_suite.sbat
sbatch --gres=gpu:1 --constraint="a100&cpu_amd_epyc_7713p" --ntasks=8 --cpus-per-task=2 --mem=90G \
  --export=ALL,VARIANT=gpu,EXTRA="--run-id ibex-gpu-$M --repeat 3" ibex_visit_suite.sbat
```

and on Shaheen `ppn`:

```bash
sbatch --exclusive --export=ALL,VARIANT=mesa,EXTRA="--run-id shaheen3-mesa-ppn-$M --repeat 3" shaheen_ppn_pv_suite.sbat
```

What each site can measure of energy (the fields are in `Testing/README.md`,
Metrics):

| Site | Node, CPU and memory | CPU package | GPU |
| :--- | :--- | :--- | :--- |
| Shaheen `workq` | yes: Cray `pm_counters` (`energy_joules`, `energy_cpu_joules`, `energy_memory_joules`, `power_mean_node_w`) | through `pm_counters` (CPU) | no GPU |
| Shaheen `ppn` | no: no `pm_counters`, and whole-node power (iLO) is not open to users | with `--exclusive` only: `amd_energy` socket counters (`rapl_package_joules`, `rapl_source` `amd_energy`) | yes (`gpu_energy_joules`) |
| Ibex | no: RAPL, perf and IPMI are root-only, and Slurm's energy plugin records 0 (24 Nov 2026) | no, for the same reason | yes (`gpu_energy_joules`) |
| Workstation | no: the board reports 0 W | RAPL `powercap` (`rapl_package_joules`) | yes (`gpu_energy_joules`) |

So for now a maintenance run on `ppn` without `--exclusive`, and on Ibex
with or without it, records GPU energy only. Execution time, CPU time and
memory are measured the same way on a whole node as on a shared one; only
the noise from other jobs goes away, so a before-and-after pair is also the
cleanest reading of how much the shared runs wander.

---

## 10. What to expect the first time

**Image tolerance.** The baselines were blessed on a GPU. Mesa llvmpipe
differs from them by anti-aliasing along contour edges. An early five-vignette
sample put the worst case at 0.39% and 0.005 was the recommendation. Running
the whole suite under llvmpipe later found two the sample did not speak for,
both stable across two ParaView versions:

| Vignette | Difference | What it is |
| :--- | ---: | :--- |
| ex02 frame 1 | 0.5042% | Over 0.005 by four ten-thousandths of a percent |
| ex05, five frames | 1.80% to 3.55% | The cycle and time annotation, ie. font rasterization |

So pass `--image-tolerance 0.0075` on any software-rendered run, and leave the
default 0.001 on a GPU. **Expect ex05 to fail anyway on a software renderer.**
No honest tolerance covers a different font engine while still catching a real
change, which is why CI leaves ex05 out of its list entirely. On the cluster,
run it, look at the diff, and record it as a known text difference rather than
widening the gate to hide it. Section 5a of `LOCAL_VALIDATION.md` has the
measurements.

**Rank count.** Every ParaView baseline was blessed at one rank and ParaView
above one rank has never been exercised on a cluster. The submission scripts
run ex04, ex05 and ex07 at 4 ranks and ex06 at 8. Expect partition-boundary
differences in `contour_points` and integrated quantities. That is real
information, not a bug. VisIt is already measured: 27 of 30 images
bit-identical at 8 ranks, with ex04 differing by 0.0134% because
integral-curve advection is partition-sensitive, and ex06 blessed at 8 ranks
because translucent geometry composites in a partition-dependent order.

**So split the first cluster run by rank count, not by suite:**

| Phase | Vignettes | Ranks | Why |
| :--- | :--- | ---: | :--- |
| 1 | ex00-ex03, ex08-ex12 | 1 | Same as the baselines. A difference here is environment, nothing else. |
| 2 | ex04, ex05, ex07 | 4 | First multi-rank ParaView. |
| 3 | ex06 | 8 | Biggest and slowest, and skips outright without its data. |

Run phase 1 with `--no-metrics` until it is clean. If phase 1 is messy, the
problem is setup and phase 2 would only bury it.

**Version differences are reported, not failed.** Two runs at the same tool
version with a metric more than 10% apart is a regression: it is flagged in
the summary report and leaves the exit code alone. Two runs
at different versions get printed with both version numbers and recorded
under `version_comparisons`, without failing, because the newest record is
often deliberately the older build.

---

## 11. Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `FAIL n generated fixture(s) missing or stale` | fixtures not built, or built by a different ParaView major.minor | `python3 Testing/prepare_machine.py`, add `--force` after a module change |
| `ParaView : unknown` | the version probe could not read the build | fixed as of `d9d6c8c`; `pvbatch --version` is tried first and unknown no longer counts as stale |
| `No matching writer found for extension: vth` | ParaView 6.1 dropped that writer | expected, the generator falls through to `.vthb` |
| Ancient pandas/matplotlib in the wheelhouse | built under the login node's Python 3.6 | `module load python/<newer>` first; the script now refuses below 3.9 |
| Every image fails by a fraction of a percent | software rendering against GPU-blessed baselines | `--image-tolerance 0.0075` |
| Only ex05 fails, by 1.8% to 3.5% | font rasterization differs from the GPU baseline | expected on a software renderer, see section 10 |
| ex08 fails on a GPU queue | the module variant is Mesa, or EGL found no device | check `$VV_PARAVIEW_MODULE` and that the job is on `ppn` with `--gres=gpu:1` |
| ex11 fails | forced offscreen | run it alone under `Scripts/run_with_display.sh` with `--no-offscreen` |
| ex06 reports SKIPPED | its 5.7 GB is not on this machine | expected; `cd data && bash fetchData.sh` if you want it |
| ex06 fails its image gate by ~70% where its data is absent (CI) | `ctx.skip()` returned instead of exiting, so the vignette rendered an empty scene and overwrote the skipped verdict | fixed 21 Oct 2026: `skip()` ends the process with `sys.exit(0)` and a skipped status is sticky in `write_results()`; see AGENTS.md |
| `sbatch` refuses the job | `ntasks-per-node x cpus-per-task` exceeds the node | 192 on Shaheen `workq`, 128 on `ppn`, as low as 30 on an Ibex GPU node |
| Suite refuses to start | preflight failed | read what `--check` said; `--skip-preflight` exists but every way a stale fixture fails looks like a regression |
| A venv copied from another machine does not work | venvs are not relocatable | rebuild it from the wheelhouse on this machine |

## 12. Testing a new ParaView or VisIt build

To check a build before it becomes a cluster's default (#92), make its module
visible and name it; the batch scripts load it instead of the default and
record the version of the `pvbatch` or `visit` they actually found:

```bash
module use /sw/vis2/<build>/modules
cd /scratch/$USER/<fresh clone of master>/Testing
# One suite at a time per clone: the second waits for the first.
J=$(VV_PARAVIEW_MODULE=paraview/6.2.1-mesa sbatch --parsable shaheen_pv_suite.sbat)
VV_VISIT_MODULE=visit/3.5.0 sbatch --dependency=afterany:$J shaheen_visit_suite.sbat
```

The GPU suites take the same variables. Run ex08 first on any GPU queue: it
proves EGL found the GPU, and without it the rest is software rendering
under a GPU label (section 7). On Shaheen `ppn`:

```bash
VV_PARAVIEW_MODULE=paraview/6.2.1-egl TESTS="8" sbatch shaheen_ppn_pv_suite.sbat
# once ex08 has passed, the full suites, one after the other:
J=$(VV_PARAVIEW_MODULE=paraview/6.2.1-egl sbatch --parsable shaheen_ppn_pv_suite.sbat)
VV_VISIT_MODULE=visit/3.5.0 sbatch --dependency=afterany:$J shaheen_ppn_visit_suite.sbat
```

On Ibex, the A100 EGL line (section 5: no `--partition` for a GPU job, and
at most 16 CPUs per A100):

```bash
sbatch --gres=gpu:1 --constraint="a100&cpu_amd_epyc_7713" --ntasks=4 --cpus-per-task=4 \
  --export=ALL,VARIANT=egl,GPU=a100,TESTS=8,VV_PARAVIEW_MODULE=paraview/6.2.1-gnu-egl ibex_pv_suite.sbat
```

Run the suites of one clone one after another (for example with
`sbatch --dependency=afterany:<job>`), never side by side.

Use a fresh clone for each build under test, and never run two builds in
one checkout at the same time: the generated fixtures (`data/topologies`,
the VisIt session) are shared by the checkout, so a job preparing them for
one build can change them under a job testing another. The generated
fixtures record the version that wrote them and are rebuilt when it
differs: `ex11_visit.session` is regenerated by `prepare_machine.py --tool
VisIt` when it was written by another VisIt, as ParaView's are. After
moving a checkout or its data, regenerate by hand, from the repository root:
`python3 Testing/prepare_machine.py --tool VisIt --force` (from `Testing/`,
`python3 prepare_machine.py --tool VisIt --force`).

A fresh clone has no ex06 data, and the suites then skip ex06 and still
pass. Fetch it in each clone before the first suite (`cd data && bash
fetchData.sh`, section 5), or record that the build was tested without
ex06. Other skips are expected and are listed in the log as well: the Ibex
batch suites leave ex11 to a separate run (section 5), so record a new
build's result together with which vignettes ran. ex06 renders the
largest data and the most plot types, so it is often where a new build
differs.

The ParaView jobs add numpy to ParaView's own Python from `sw/pv-site`, built
for Python 3.12. If the new build's Python is another version, build a
matching site and pass it as `VV_PV_SITE=<dir>`; otherwise Python Annotation
renders "(error)" and ex05 fails its image check.

On Ibex the ParaView names carry `-gnu-` (`paraview/6.2.1-gnu-egl`,
`paraview/6.2.1-gnu-mesa`). `sbatch` passes the `module use` and the
variable on to the job. A short name (`paraview`, `visit`) loads that
site's default and the full name it loaded is recorded. A name that does
not load, or loads without supplying `pvbatch` or `visit`, stops the job
with an error, since a module system can report success for a module it did
not find.

The baselines belong to each test, not to a version, so a new build is
compared against the same images. The suite passes when its log ends without
`Unexpected test failure detected` and `test_suite.py` exits 0 (13 means a
failure). If a new build differs only in rendering, look at the diffs before
re-blessing anything (section 10, and "How Baselines Work" in `README.md`).

**VisIt 3.5.0 and ParaView 6.2.1 on Shaheen, Ibex and the workstation
(12 Nov 2026).** The full suites on both builds were compared against the
baselines, and what differed was re-blessed after looking at each frame:

* VisIt ex01, ex02, ex03 and ex11 (`shaheen3-cpu`, `shaheen3-ppn` and
  `ibex-cpu`; Ibex's ex11 run on the login node, see section 5): 0.8% of
  each frame, all in the legend, whose text layout changed in 3.5.0.
* VisIt ex06: see "ex06's QRAIN limits are fixed" (section 6).
* The shared baselines, blessed on the workstation (section 4): VisIt ex01,
  ex02, ex03, ex10 and ex11 (the legend text, 0.6 to 0.8%) and ex05
  (0.3%: the "Cycle / Time" annotation draws noticeably smaller in 3.5.0),
  which the workstation's 0.1% tolerance catches. ParaView 6.2.1 matched
  every shared baseline there and needed nothing.
* ParaView ex06 (`shaheen3-cpu` and `ibex-cpu`): 12.1% and 11.8%, all in
  the Surface LIC noise texture on the ground plane. ParaView 6.2.1 with EGL
  on Shaheen `ppn` matched its baselines and needed nothing; so did
  ParaView's ex11 on Ibex.
* ParaView EGL on Ibex: one baseline for every GPU, the shared GPU-blessed
  set. A GPU renders the same images whatever its generation: on 12 Nov 2026
  the A100, V100, P100, RTX 2080 Ti and GTX 1080 Ti each matched the shared
  baselines in every vignette (worst 0.001% of pixels, ex06), jobs 55527860,
  55527928, 55527967, 55527978 and 55528133. So there are no
  `ibex-egl-<gpu>` image directories; the `--machine_name ibex-egl-<gpu>` the
  batch script passes only keys each GPU's performance record. Mesa (CPU)
  has its own set, `ibex-cpu`.
* VisIt 3.5.0 prints the GridInformation query as `dims={Nx=50,Ny=50,Nz=50}`
  where 3.4 printed `dims={50,50,50}`; ex00 and ex05 drop the labels, so
  their shared `known_good_value.txt` holds for both versions.

Each Ibex image is pixel identical to its Shaheen counterpart. With these,
both suites pass on the new builds on Shaheen, Ibex and the workstation,
and VisIt 3.4.2
and ParaView 6.1.0 fail the re-blessed images. Since then the two
`MODULES.sh` scripts load VisIt 3.5.0 and ParaView 6.2.1 by default on
Shaheen and Ibex, from each cluster's vis2 tree (`module use`) until the
builds are released into the site tree.

### Retesting an older build

Re-blessing for a new build overwrites the old images, so afterwards the
previous build fails wherever the new one draws differently, even when
nothing is wrong with it. To retest an older build on a machine, after a
system update for example, or to confirm a rollback, judge it against the
images it was blessed with. Git keeps them, and a tag names them:

| Tag | Baselines for |
|---|---|
| `baselines/visit-3.4.2-paraview-6.1.0` | VisIt 3.4.2 and ParaView 6.1.0, before the 12 Nov 2026 re-bless |

```bash
git fetch --tags
VV_VISIT_MODULE=visit/3.4.2 \
  EXTRA="--no-metrics --baseline-ref baselines/visit-3.4.2-paraview-6.1.0" \
  sbatch shaheen_visit_suite.sbat
```

`--baseline-ref` reads every baseline (images, numbers, CSVs, known-good
text, machine directories and shared) from the tagged commit, into a
temporary directory, and leaves the working tree alone. The summary report
records, for each vignette, which ref its comparisons used
(`baseline_ref`, null for the working tree). It cannot be combined with
`--bless`, `--submit` or `--generate-metrics`: the vignettes must run in
the same suite invocation, which is how the batch scripts run them. Only
the baselines come from the tag: the vignettes run as they are now, so if a
vignette changed after the tag, check out the tag itself instead.

Before re-blessing for the next build, tag the commit whose baselines match
the outgoing one (`git tag -a baselines/<tool>-<version> <commit>`, then
`git push origin <tag>`) and add it to the table above.

---

## 13. Gray-Scott builds for the in situ vignettes

The gsNN vignettes (`In_Situ_Vignettes/`) run the Gray-Scott miniapp with an
in situ backend. Ascent 0.9.6 brings its own Viskores, and the ParaView every
site uses for Catalyst has Viskores on and ships its own ADIOS2, so the two
cannot share one process: every site builds **two binaries**, one per backend, and points the harness
at each through `GS_BIN_CATALYST` and `GS_BIN_ASCENT` (#182, #247). The
workstation and Ibex have a `MODULES-catalyst.sh` and a `MODULES-ascent.sh`
per build; source the one for the backend. Shaheen has no per-install file:
source `sites/shaheen/MODULES.sh` (the build toolchain), load
`paraview/6.2.1-mesa` for the Catalyst binary only (the Ascent binary must run
without a ParaView module, which would bring a second ADIOS2 and Viskores), and
set the two variables to the installs you built:

```bash
source Miniapps/gray-scott/sites/shaheen/MODULES.sh
export GS_BIN_CATALYST=<catalyst prefix>/gray-scott   # run with paraview/6.2.1-mesa loaded
export GS_BIN_ASCENT=<ascent prefix>/gray-scott       # run with no ParaView module
```

Then run a vignette with its own `run_local.sh`, which launches each
variant through `In_Situ_Vignettes/common/gs_vignette.py`. Each variant runs
in its own environment: the file named by `GS_MODULES_CATALYST` /
`GS_MODULES_ASCENT` (the run stops if a named file does not exist), else the
`MODULES.sh` beside its binary, else the current shell's environment
unchanged, with no check. On the workstation and Ibex these are the site's
`MODULES-catalyst.sh` and `MODULES-ascent.sh`. On Shaheen no build script
writes one, so write two beside the binaries (or anywhere, and name them):
the Catalyst one loads ParaView and names its Catalyst implementation, which
the run otherwise looks for in a `CMakeCache.txt` beside the binary that an
install does not have; the Ascent one loads no ParaView.

```bash
# <catalyst prefix>/MODULES.sh
source <repo>/Miniapps/gray-scott/sites/shaheen/MODULES.sh
module load paraview/6.2.1-mesa
export CATALYST_LIB=/sw/vis2/shaheen3.2026.11/paraview-build-6.2.1/install/lib/catalyst
export GS_BIN=<catalyst prefix>/gray-scott
# <ascent prefix>/MODULES.sh
source <repo>/Miniapps/gray-scott/sites/shaheen/MODULES.sh
export GS_BIN=<ascent prefix>/gray-scott
```

Then, with the two files named (on the workstation, as here) or beside the
binaries:

```bash
GS_MODULES_CATALYST=Miniapps/gray-scott/sites/<site>/MODULES-catalyst.sh \
GS_MODULES_ASCENT=Miniapps/gray-scott/sites/<site>/MODULES-ascent.sh \
RANKS=2 In_Situ_Vignettes/gs01_firstInSituImage/run_local.sh
```

The regression suite runs them with `--test_type insitu`: see "The in situ
suite" in `Testing/README.md`.

| Site | Dependencies | Catalyst binary | Ascent binary |
|---|---|---|---|
| Workstation | `sites/kw61316/build-gs-deps.sh <deps>`: ParaView 6.2.1 superbuild with Viskores and its own ADIOS2 2.12.1 (as the site modules), a five-module VTK with Viskores off, ADIOS2 52de5a205-noarena, Ascent 0.9.6 + mesh-index patch | `sites/kw61316/build-gs-catalyst.sh <deps> <prefix>` (that ParaView and its ADIOS2) | `sites/kw61316/build-gs-ascent.sh <deps> <prefix>` (Ascent's Viskores, the minimal VTK, ADIOS2 52de5a205-noarena) |
| Ibex | prebuilt in `/ibex/user/kressjm/vv-gs-builds/deps` (`sites/ibex/build-vtk-noviskores.sh` for the minimal VTK) | `sites/ibex/build-gs-catalyst.sh` (site ParaView 6.2.1, its ADIOS2 2.12.1) | `sites/ibex/build-gs-ascent.sh` |
| Shaheen | `sites/shaheen/build-adios2.sh`, `build-ascent.sh`, `build-paraview.sh` (long builds on login5) | the Catalyst block in `sites/shaheen/README.md`, "Vignette builds" (site ParaView 6.2.1, its ADIOS2) | the Ascent block in the same section: `build-gray-scott.sh build-gs-ascent <prefix>` with `-DENABLE_CATALYST=OFF` and the patched Ascent and noarena ADIOS2 directories it lists |

On the workstation, from the repository root (about an hour the first time,
mostly ParaView and Ascent's dependencies, and about 9 GB of disk; later
runs reuse what is built):

```bash
export PATH=~/packages/cmake-3.31.9-linux-x86_64/bin:$PATH   # ParaView 6.2.1's Catalyst needs CMake >= 3.26
Miniapps/gray-scott/sites/kw61316/build-gs-deps.sh ~/packages/vv-gs-deps
Miniapps/gray-scott/sites/kw61316/build-gs-catalyst.sh ~/packages/vv-gs-deps ~/packages/vv-gs-builds/install-catalyst
Miniapps/gray-scott/sites/kw61316/build-gs-ascent.sh ~/packages/vv-gs-deps ~/packages/vv-gs-builds/install-ascent
source Miniapps/gray-scott/sites/kw61316/MODULES-catalyst.sh   # or MODULES-ascent.sh
```

On the workstation, each binary is built from the checkout that holds the
script, so rebuild after pulling changes to `Miniapps/gray-scott`. The Ibex
scripts build a fixed tree (`b33ee2b9`), not their own checkout, and the
Ibex and Shaheen scripts name their current install directories (built from master
`b33ee2b9` on 8 Dec 2026); a new build gets a new directory. On Ibex, the
site's `MODULES-*.sh` moves to it in the same pull request. Shaheen has no
file that selects an install (`sites/shaheen/MODULES.sh` sets the toolchain
only): point `GS_BIN_CATALYST` and `GS_BIN_ASCENT` at the new binaries, as
above.
