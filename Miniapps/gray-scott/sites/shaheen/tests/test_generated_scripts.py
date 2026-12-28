#!/usr/bin/env python3
"""Tests for the Shaheen experiment generator (generate_experiments.py).

Each test pins down a failure the November 2026 Paper 2 sweep hit on Shaheen
III, so it cannot come back unnoticed (sites/shaheen/README.md has the
measurements). The generator runs once, into a temporary directory, with stub
binaries and the sweep's own flags (--telemetry --repeats 3; --catalyst-stage
needs a real build and is left out). No Slurm is needed: sbatch and squeue
are stubbed where a script calls them.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_generated_scripts.py
"""
import contextlib
import glob
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SHAHEEN = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(SHAHEEN, "..", "..", "..", ".."))
GENERATOR = os.path.join(SHAHEEN, "2026-WOIV-scripts", "generate_experiments.py")
AUDIT_DIR = os.path.join(SHAHEEN, "large-runs")

# Runs whose output is recorded and deleted by their reduction (DATA_CLEANUP):
# every data run and every baseline. Renders keep their images, and the
# initialisations keep the checkpoints every other run restarts from.
CLEANED = re.compile(r"_(data|baseline)(_r\d\d)?$")


def write_stub(path, body):
    with open(path, "w") as f:
        f.write("#!/bin/bash\n" + body + "\n")
    os.chmod(path, 0o755)


class GeneratedScripts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vv-gen-test-")
        bin_dir = os.path.join(cls.tmp, "bin")
        os.makedirs(bin_dir)
        for b in ("gray-scott", "analysis-reader"):
            write_stub(os.path.join(bin_dir, b), "exit 0")
        cls.runs = os.path.join(cls.tmp, "runs")
        cls.scripts = os.path.join(cls.tmp, "scripts")
        r = subprocess.run(
            [
                sys.executable,
                GENERATOR,
                "--repo-path",
                REPO,
                "--bin-path",
                bin_dir,
                "--results-dir",
                cls.runs,
                "--output-dir",
                cls.scripts,
                "--telemetry",
                "--repeats",
                "3",
            ],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise RuntimeError(f"generator failed:\n{r.stdout}\n{r.stderr}")
        cls.jobs = sorted(glob.glob(os.path.join(cls.scripts, "*.sbat")))
        cls.ids = [os.path.basename(j)[:-5] for j in cls.jobs]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def read(self, path):
        with open(path) as f:
            return f.read()

    def reduce_path(self, run_id):
        return os.path.join(self.runs, run_id, "reduce.sbat")

    # --- shape -------------------------------------------------------------

    def test_generates_the_sweep(self):
        self.assertGreater(len(self.jobs), 700)
        self.assertTrue(any(i.startswith("init_") for i in self.ids))
        self.assertFalse(
            any("kombyne" in i for i in self.ids),
            "a gray-scott without Kombyne gets no Kombyne jobs (#165)",
        )

    def test_every_script_parses(self):
        scripts = self.jobs + [self.reduce_path(i) for i in self.ids]
        bad = []
        for s in scripts:
            if os.path.exists(s):
                r = subprocess.run(["bash", "-n", s], capture_output=True, text=True)
                if r.returncode != 0:
                    bad.append(f"{s}: {r.stderr.strip()}")
        self.assertEqual(bad, [])

    # --- the run job -------------------------------------------------------

    def test_reduction_is_submitted_before_the_run(self):
        # A job killed by a node failure, the time limit or a cancel used to
        # submit no reduction, so its output stayed on disk (3 TB, 24 Nov 2026).
        for job in self.jobs:
            s = self.read(job)
            owner = s.find("> $OUTPUT_DIR/run_job.txt")
            early = s.find("--dependency=afterany:$SLURM_JOB_ID")
            libs = s.find("library_provenance.py")
            if libs != -1:
                # The library report is written only once this job owns the
                # run directory (CodeRabbit on #201).
                self.assertLess(owner, libs, "library report before run_job.txt")
            start = s.find('echo "PHASE run_start')
            with self.subTest(job=os.path.basename(job)):
                self.assertNotEqual(owner, -1, "run_job.txt not written")
                self.assertNotEqual(early, -1, "no afterany reduction")
                self.assertLess(owner, early, "owner marker must precede the reduction")
                self.assertLess(early, start, "reduction must be queued before the run")
                self.assertIn("REDUCE_SUBMIT_FAILED", s, "end-of-job fallback missing")
                self.assertIn(
                    "#SBATCH --no-requeue",
                    s,
                    "a requeued run would lose its output to its queued reduction",
                )

    # --- the reduction -----------------------------------------------------

    def test_cleanup_covers_data_runs_and_baselines_only(self):
        for i in self.ids:
            path = self.reduce_path(i)
            if not os.path.exists(path):
                continue
            with self.subTest(run=i):
                has = "DATA_RECORD=" in self.read(path)
                self.assertEqual(has, bool(CLEANED.search(i)))

    def test_ascent_cleanup_includes_its_run_directory_output(self):
        # Ascent writes ascent_data.cycle_* beside data/, which the cleanup
        # missed until #162 (about 5 TB of the sweep).
        ascent = [i for i in self.ids if re.search(r"_ascent_data(_r\d\d)?$", i)]
        self.assertTrue(ascent)
        for i in ascent:
            with self.subTest(run=i):
                self.assertIn("ascent_data.cycle_*", self.read(self.reduce_path(i)))

    def test_ownership_is_checked_before_anything_is_deleted(self):
        # A reduction held for a killed job must not delete a later run's
        # output (CodeRabbit on #167).
        for i in self.ids:
            path = self.reduce_path(i)
            if not os.path.exists(path):
                continue
            s = self.read(path)
            lock = s.find("mkdir $LOCK")
            owner = s.find("OWNER_RUN=$(cat $OUTPUT_DIR/run_job.txt")
            with self.subTest(run=i):
                self.assertNotEqual(lock, -1)
                self.assertNotEqual(owner, -1)
                self.assertLess(lock, owner)
                # Every deletion or archive comes after the check; removing
                # this reduction's own lock (the EXIT trap) is the exception.
                for marker in ("DATA_RECORD=", "rm -", "tar -czf", "mv "):
                    for m in re.finditer(re.escape(marker), s):
                        line = s[
                            s.rfind("\n", 0, m.start()) + 1 : s.find("\n", m.start())
                        ]
                        if line.lstrip().startswith("#") or "$LOCK" in line:
                            continue
                        self.assertLess(
                            owner,
                            m.start(),
                            f"{line.strip()!r} before the ownership check",
                        )

    # --- settings ----------------------------------------------------------

    def test_only_paper1_inline_data_runs_overwrite(self):
        # Overwriting made the Catalyst write 63% slower per step (64+4 A/B,
        # 24 Nov 2026); Paper 2 inline and in transit must match (#163).
        for i in self.ids:
            path = os.path.join(self.runs, i, "settings.json")
            if not os.path.exists(path):
                continue
            with open(path) as f:
                ow = json.load(f).get("overwrite_last_step")
            expect = (
                i.startswith("paper1_")
                and "_inline_" in i
                and bool(re.search(r"_data$", i))
            )
            with self.subTest(run=i):
                self.assertEqual(bool(ow), expect)

    def sim_srun(self, script):
        # The simulation's launch: the srun line that runs $EXE_SIM, with its
        # continuation lines, up to the program (MPMD adds ": reader" after).
        m = re.search(
            r"\nsrun [^\n]*\\\n(?:[^\n]*\\\n)*?\s*\$EXE_SIM", self.read(script)
        )
        return re.sub(r"\s+", " ", m.group(0)).strip() if m else None

    def test_paper2_jobs_set_no_job_wide_cpu_layout(self):
        # A job-wide --cpus-per-task / --hint=nomultithread made Slurm
        # allocate one hardware thread per core, which changed the
        # simulation's binding under the same srun line: inline steps 0.088 s
        # against 0.032 s in transit at 1024 nodes (A/B, 29 Nov 2026).
        # Paper 1 keeps the header it ran with (#71).
        for job, i in zip(self.jobs, self.ids):
            if i.startswith("paper1_"):
                continue
            header = "\n".join(
                line
                for line in self.read(job).splitlines()
                if line.startswith("#SBATCH")
            )
            with self.subTest(job=i):
                self.assertNotIn("#SBATCH --cpus-per-task", header)
                self.assertNotIn("#SBATCH --hint=", header)

    def test_inline_and_in_transit_launch_the_simulation_alike(self):
        # Compare like with like: the same srun options for the simulation in
        # both modes, apart from the in transit launches' own extras.
        def norm(line):
            for extra in (
                " --kill-on-bad-exit=1",
                " --network=job_vni",
                " --nodelist=$SIM_NODELIST",
            ):
                line = line.replace(extra, "")
            return re.sub(r"--nodes=\d+ --ntasks=\d+", "--nodes=N --ntasks=P", line)

        launches = {}
        for job, i in zip(self.jobs, self.ids):
            if not re.match(r"(paper2_|pipe_|scale_|xport_)", i):
                continue
            line = self.sim_srun(job)
            if line:
                launches.setdefault(norm(line), []).append(i)
        self.assertEqual(len(launches), 1, {k: v[:3] for k, v in launches.items()})

    def test_simulation_ranks_spread_over_all_cores(self):
        # One thread per rank, pinned by OMP_PROC_BIND to the first CPU of
        # its mask. Each socket's 32 ranks occupy 32 cores either way; with 3
        # CPUs per rank they lie within the first 48 of its 96 cores and the
        # stencil ran at 98 ms, against 78 ms spread over all 96 with 6 CPUs
        # (3 whole cores) per rank (256 nodes, 30 Nov 2026). Paper 1 keeps
        # the 3 it ran with (#71).
        seen = set()
        for job, i in zip(self.jobs, self.ids):
            line = self.sim_srun(job)
            if not line:
                continue
            want = 3 if i.startswith("paper1_") else 6
            with self.subTest(job=i):
                self.assertIn(" --ntasks-per-node=64 ", line)
                self.assertIn(f" --cpus-per-task={want} ", line)
                self.assertIn(" --cpu-bind=threads", line)
            seen.add(want)
        self.assertEqual(seen, {3, 6})

    # --- behaviour, with stubs ---------------------------------------------

    def exports(self, script):
        # The job-wide environment the simulation's srun inherits: the last
        # export of each name before the launch.
        env = {}
        for line in self.read(script).splitlines():
            m = re.match(r"export (OMP_\w+|LP_NUM_THREADS)=(\S+)$", line)
            if m:
                env[m.group(1)] = m.group(2)
        return env

    def test_inline_catalyst_threads_use_the_rank_mask(self):
        # Pinned to the rank's first CPU, inline Catalyst's TBB and llvmpipe
        # threads all ran on one core: 0.88 s per slice output and 1.77 s per
        # isosurface at 64 nodes, against 0.62 and 1.04 s unbound on the
        # rank's 6 CPUs (30 Nov 2026). Ascent keeps the binding (its OpenMP
        # rendering was slower unbound), as do in transit and Paper 1 jobs.
        seen = set()
        for job, i in zip(self.jobs, self.ids):
            if not re.match(r"paper[12]_", i) or "_data" in i:
                continue
            env = self.exports(job)
            inline_catalyst = (
                i.startswith("paper2_") and "_catalyst_" in i and "transit" not in i
            )
            with self.subTest(job=i):
                if inline_catalyst:
                    self.assertEqual(env.get("OMP_PROC_BIND"), "false")
                    self.assertEqual(env.get("LP_NUM_THREADS"), "6")
                    self.assertEqual(env.get("OMP_NUM_THREADS"), "6")
                else:
                    self.assertEqual(env.get("OMP_PROC_BIND"), "spread")
                    self.assertEqual(env.get("LP_NUM_THREADS"), "1")
            seen.add(inline_catalyst)
        self.assertEqual(seen, {True, False})

    def test_inline_catalyst_logs_stage_timers_on_rank_0_only(self):
        # #254: inline execute holds the PNG write; the reader's stage timers
        # (png_write) split it out. One log per simulation rank would be
        # 32,768+ files, so rank 0 only.
        seen = 0
        for job in self.jobs:
            i = os.path.basename(job)[:-5]
            if not (
                i.startswith("paper2_") and "_catalyst_" in i and "transit" not in i
            ):
                continue
            env = dict(
                re.findall(r"^export (GS_CATALYST_\w+)=(\S+)$", self.read(job), re.M)
            )
            seen += 1
            with self.subTest(job=i):
                self.assertEqual(env.get("GS_CATALYST_TIMERS"), "1")
                self.assertEqual(env.get("GS_CATALYST_TIMERS_RANKS"), "0")
        self.assertGreater(seen, 0)
        sys.path.insert(0, os.path.join(SHAHEEN, "2026-WOIV-scripts"))
        import generate_experiments as ge

        prologue = ge.CATALYST_TIMERS_PROLOGUE.replace("{{", "{").replace("}}", "}")
        compile(prologue, "prologue", "exec")
        self.assertIn('_gs_only.split(",")', prologue)

    def test_telemetry_sampler_loop_forks_only_date(self):
        # Slurm starts the sampler (an --overlap step) on CPUs 0 and 192, the
        # core local rank 0 runs on. Its 1 Hz loop forked about 20 processes
        # a second (cut, cat, awk, sleep), and at 1024 nodes the simulation
        # step took 37 ms against 27 ms with the sampler stopped or reading
        # with builtins (30 Nov 2026). Only date may fork in the loop.
        path = os.path.join(SHAHEEN, "2026-WOIV-scripts", "node_sampler.sh")
        text = open(path).read()
        loop = text[text.index("while :; do") : text.rindex("done")]
        subs = re.findall(r"\$\((\S+)", loop)
        self.assertEqual(set(subs), {"date"}, subs)
        for cmd in ("cut ", "cat ", "awk ", "sleep ", "| "):
            with self.subTest(cmd=cmd):
                self.assertNotIn(cmd, loop)

    # --- behaviour, with stubs ---------------------------------------------

    def test_every_job_and_reduction_charges_k01(self):
        # No account charges the shared allocation (7 Dec 2026: about 975
        # core-hours by mistake).
        for path in self.jobs + [self.reduce_path(i) for i in self.ids]:
            if os.path.exists(path):
                with self.subTest(path=os.path.basename(path)):
                    self.assertIn("#SBATCH --account=k01\n", self.read(path))

    def test_telemetry_records_manifest_probes_and_idle_baseline(self):
        # #254: run.json before the run, without Darshan preloaded (its
        # ldd must see the programs alone); a storage probe at both ends;
        # the idle baseline after the sampler starts and before run_start.
        seen = 0
        for job in self.jobs:
            s = self.read(job)
            if "node_sampler.sh" not in s:
                continue
            seen += 1
            with self.subTest(job=os.path.basename(job)):
                manifest = s.index("run_manifest.py --out $TEL/run.json")
                self.assertLess(manifest, s.index("export LD_PRELOAD="))
                self.assertIn("--preload ", s[manifest : s.index("export LD_PRELOAD=")])
                call = s[manifest : s.index('|| echo "run manifest failed')]
                self.assertEqual(
                    "--exe stage=" in call,
                    "transit" in os.path.basename(job),
                    "only a transit run records the reader as a program",
                )
                self.assertLess(
                    s.index("storage_start.json"), s.index("PHASE run_start")
                )
                self.assertLess(s.index("PHASE run_end"), s.index("storage_end.json"))
                # a sample after run_end on every node before the sampler stops
                end = s.index("PHASE run_end")
                self.assertLess(end, s.index("sleep 2\nkill $TEL_PID"))
                sampler = s.index("node_sampler.sh $TEL/nodes")
                self.assertLess(sampler, s.index("PHASE idle_start"))
                # every node's sampler has samples before the idle span starts
                # (8 Dec 2026: first samples 0.1-0.4 s after the marker)
                wait = s.index('[ "${n:-0}" -ge "$SLURM_NNODES" ] && break')
                self.assertNotIn(
                    "wc -l", s[sampler:wait]
                )  # one awk, not a process per node
                self.assertLess(sampler, wait)
                self.assertLess(wait, s.index("PHASE idle_start"))
                self.assertLess(s.index("PHASE idle_end"), s.index("PHASE run_start"))
                nodes = int(re.search(r"^#SBATCH --nodes=(\d+)", s, re.M).group(1))
                self.assertIn("sleep %d\n" % (30 if nodes <= 64 else 10), s)
        self.assertGreater(seen, 700)

    def test_reduction_saves_phases_manifest_and_probes(self):
        i = next(i for i in self.ids if i.startswith("paper2_"))
        r = self.read(self.reduce_path(i))
        self.assertIn(
            "grep '^PHASE ' $OUTPUT_DIR/slurm-$RUN_JOB.out > $TEL/phases.txt", r
        )
        self.assertIn("darshan_by_program.py --sim-ranks ", r)
        self.assertNotIn("{sim_ranks}", r)
        for f in ("run", "storage_start", "storage_end"):
            self.assertIn('cp $TEL/$f.json "', r)
            self.assertIn(f"_{f}.json", r)

    def data_run(self):
        return next(
            i for i in self.ids if re.search(r"^paper2_strong_.*_adios_data_r01$", i)
        )

    def run_reduce(self, run_id, run_job_id):
        env = dict(os.environ, RUN_JOB_ID=str(run_job_id), SLURM_JOB_ID="999")
        return subprocess.run(
            ["bash", self.reduce_path(run_id)],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_reduction_for_another_job_keeps_the_output(self):
        i = self.data_run()
        d = os.path.join(self.runs, i)
        os.makedirs(os.path.join(d, "data"), exist_ok=True)
        open(os.path.join(d, "data", "step.bp"), "w").close()
        record = os.path.join(self.runs, f"{i}_data_output.json")
        try:
            with open(os.path.join(d, "run_job.txt"), "w") as f:
                f.write("200\n")
            r = self.run_reduce(i, 100)
            self.assertIn("does nothing", r.stdout)
            self.assertTrue(os.path.exists(os.path.join(d, "data", "step.bp")))
            self.assertFalse(os.path.exists(record))
            # The owning job's reduction records, then deletes.
            with open(os.path.join(d, "run_job.txt"), "w") as f:
                f.write("100\n")
            self.run_reduce(i, 100)
            self.assertFalse(os.path.exists(os.path.join(d, "data")))
            with open(record) as f:
                self.assertIn('"job": "100"', f.read())
        finally:
            for p in (record, os.path.join(d, "run_job.txt")):
                if os.path.exists(p):
                    os.remove(p)
            shutil.rmtree(os.path.join(d, "reduce.lock"), ignore_errors=True)

    def lock_wait_loop(self):
        s = self.read(os.path.join(self.scripts, self.data_run() + ".sbat"))
        start = s.index('echo "$SLURM_JOB_ID" > $OUTPUT_DIR/run_job.txt')
        end = s.index("\ndone\n", start) + len("\ndone\n")
        return s[start:end].replace("sleep 30", "sleep 0").replace("sleep 5", "sleep 0")

    def run_loop(self, live_polls):
        t = tempfile.mkdtemp(dir=self.tmp)
        out = os.path.join(t, "out")
        os.makedirs(os.path.join(out, "reduce.lock"))
        with open(os.path.join(out, "reduce.lock", "job"), "w") as f:
            f.write("12345\n")
        bin_dir = os.path.join(t, "bin")
        os.makedirs(bin_dir)
        count = os.path.join(t, "n")
        # squeue lists the lock's job for the first live_polls calls.
        write_stub(
            os.path.join(bin_dir, "squeue"),
            f"n=$(cat {count} 2>/dev/null || echo 0); n=$((n+1)); echo $n > {count}\n"
            f"[ $n -le {live_polls} ] && echo 12345; exit 0",
        )
        loop = os.path.join(t, "loop.sh")
        with open(loop, "w") as f:
            f.write(self.lock_wait_loop())
        env = dict(
            os.environ,
            OUTPUT_DIR=out,
            SLURM_JOB_ID="777",
            PATH=bin_dir + os.pathsep + os.environ["PATH"],
        )
        r = subprocess.run(
            ["bash", loop], env=env, capture_output=True, text=True, timeout=60
        )
        with open(os.path.join(out, "run_job.txt")) as f:
            return r, f.read().strip()

    def test_run_waits_for_a_running_reduction(self):
        r, owner = self.run_loop(live_polls=2)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(owner, "777")
        self.assertEqual(r.stdout.count("Waiting for reduction job 12345"), 2)

    def test_run_ignores_a_stale_lock(self):
        r, owner = self.run_loop(live_polls=0)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("Waiting", r.stdout)


class KombyneSelection(unittest.TestCase):
    """Paper 1's Kombyne jobs follow the backends gray-scott records (#165).

    The Shaheen build cannot have Kombyne, and a Kombyne job there stops at
    start-up, so the generator reads the backend list the binary records
    ("pvti,...,kombynelite", from gs_build_info) unless told otherwise.
    """

    KOMBYNE_IDS = {
        "paper1_func_N0064_inline_kombyne_data",
        "paper1_func_N0064_inline_kombyne_render",
    }

    def generate(self, backends, *flags, stale=False, unreadable=False):
        tmp = tempfile.mkdtemp(prefix="vv-gen-kombyne-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(bin_dir)
        # The stub carries the list as the real binary does: a plain string.
        write_stub(
            os.path.join(bin_dir, "gray-scott"),
            f"# {backends}\nexit 0" if backends else "exit 0",
        )
        write_stub(os.path.join(bin_dir, "analysis-reader"), "exit 0")
        if unreadable:
            # A directory cannot be opened as a file even by root, where a
            # chmod would be bypassed (CAP_DAC_OVERRIDE).
            gs = os.path.join(bin_dir, "gray-scott")
            os.remove(gs)
            os.makedirs(gs)
        scripts = os.path.join(tmp, "scripts")
        if stale:
            os.makedirs(scripts)
            for i in self.KOMBYNE_IDS:
                open(os.path.join(scripts, i + ".sbat"), "w").close()
        r = subprocess.run(
            [
                sys.executable,
                GENERATOR,
                "--repo-path",
                REPO,
                "--bin-path",
                bin_dir,
                "--results-dir",
                os.path.join(tmp, "runs"),
                "--output-dir",
                scripts,
                *flags,
            ],
            capture_output=True,
            text=True,
        )
        ids = {
            os.path.basename(j)[:-5] for j in glob.glob(os.path.join(scripts, "*.sbat"))
        }
        return r, ids

    def test_auto_follows_the_recorded_backends(self):
        r, ids = self.generate("pvti,catalyst,ascent,adios2,kombynelite")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.KOMBYNE_IDS <= ids)

    def test_auto_without_kombyne_removes_stale_scripts(self):
        r, ids = self.generate("pvti,catalyst,ascent,adios2", stale=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.KOMBYNE_IDS & ids)

    def test_a_binary_without_a_backend_list_has_no_kombyne(self):
        r, ids = self.generate("")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.KOMBYNE_IDS & ids)

    def test_on_stops_for_a_build_without_kombyne(self):
        for flag in (["--kombyne", "on"], ["--with-kombyne"]):
            r, _ = self.generate("pvti,catalyst,ascent,adios2", *flag)
            self.assertEqual(r.returncode, 2, flag)
            self.assertIn("has no Kombyne", r.stderr)

    def test_an_unreadable_binary_stops_auto(self):
        # A failed reading is unknown, not "no Kombyne": it must not drop or
        # delete the Kombyne scripts. The build provenance check would stop
        # first, so let it through to reach the Kombyne check.
        r, ids = self.generate(
            "pvti,kombynelite", "--allow-mixed-builds", stale=True, unreadable=True
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("cannot read", r.stderr)
        self.assertTrue(self.KOMBYNE_IDS <= ids)

    def test_off_skips_kombyne_even_when_built(self):
        r, ids = self.generate("pvti,kombynelite", "--kombyne", "off")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.KOMBYNE_IDS & ids)


class RerunOnNewBuild(unittest.TestCase):
    """29 Nov 2026: the sweep moved to a patched ParaView with most runs done.

    The finished runs' settings name the stock build they ran with; a full
    generation must refuse to overwrite them, and --only-runs regenerates
    just the runs to be redone without touching the others.
    """

    STOCK = "/scratch/kressjm/Visualization_Vignettes/software/paraview-6.2.1-gcc13-build/install/lib/catalyst"
    REDO = "paper2_strong_N0256_catalyst_volume_r01"
    DONE = "paper2_strong_N0256_catalyst_render_r01"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vv-gen-only-")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        for b in ("gray-scott", "analysis-reader"):
            write_stub(os.path.join(self.bin, b), "exit 0")
        self.runs = os.path.join(self.tmp, "runs")
        self.scripts = os.path.join(self.tmp, "scripts")
        # A finished run on the stock build.
        done = os.path.join(self.runs, self.DONE)
        os.makedirs(done)
        self.done_settings = os.path.join(done, "settings.json")
        with open(self.done_settings, "w") as f:
            json.dump({"catalyst_lib_path": self.STOCK}, f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def generate(self, *extra):
        return subprocess.run(
            [
                sys.executable,
                GENERATOR,
                "--repo-path",
                REPO,
                "--bin-path",
                self.bin,
                "--results-dir",
                self.runs,
                "--output-dir",
                self.scripts,
                "--telemetry",
                "--repeats",
                "3",
                *extra,
            ],
            capture_output=True,
            text=True,
        )

    def only_file(self, *ids):
        path = os.path.join(self.tmp, "only.txt")
        with open(path, "w") as f:
            f.write("\n".join(ids) + "\n")
        return path

    def test_full_generation_keeps_a_finished_runs_build(self):
        r = self.generate()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("catalyst_lib_path", r.stdout + r.stderr)
        with open(self.done_settings) as f:
            self.assertEqual(json.load(f)["catalyst_lib_path"], self.STOCK)

    def test_only_runs_generates_just_those(self):
        r = self.generate("--only-runs", self.only_file(self.REDO))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Only the redone run's script, beside the disk-size manifest, which
        # still lists every run (#198: a feeder reads it).
        self.assertEqual(
            sorted(os.listdir(self.scripts)), [self.REDO + ".sbat", "run_sizes.tsv"]
        )
        with open(os.path.join(self.scripts, "run_sizes.tsv")) as f:
            self.assertGreater(len(f.read().splitlines()), 100)
        with open(self.done_settings) as f:
            self.assertEqual(json.load(f), {"catalyst_lib_path": self.STOCK})
        with open(os.path.join(self.runs, self.REDO, "settings.json")) as f:
            self.assertIn("blocksort", json.load(f)["catalyst_lib_path"])

    def test_only_runs_refuses_an_unknown_id(self):
        r = self.generate(
            "--only-runs",
            self.only_file(self.REDO, "paper2_strong_N0256_catalyst_volme_r01"),
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("volme", r.stderr)
        self.assertFalse(os.path.exists(self.scripts) and os.listdir(self.scripts))


class OneParaView(unittest.TestCase):
    """Gray-Scott, the reader and the Catalyst implementation load one VTK.

    A binary built against another ParaView install than CATALYST_LIB_PATH
    loads part of VTK from each (29 Nov 2026: stock VTK Common beside the
    patched RemotingViews), so config.bash, which builds the binaries, and
    the generator must name the same install, and the patches the README
    tells a build to apply must be in patches/.
    """

    def test_config_and_generator_name_the_same_paraview(self):
        with open(GENERATOR) as f:
            m = re.search(r'^CATALYST_LIB_PATH = "(.*)/lib/catalyst"$', f.read(), re.M)
        self.assertIsNotNone(m)
        install = m.group(1)
        with open(os.path.join(SHAHEEN, "config.bash")) as f:
            dirs = re.findall(r"-D(?:catalyst|VTK)_DIR=(\S+)", f.read())
        self.assertEqual(len(dirs), 2)
        for d in dirs:
            self.assertTrue(d.startswith(install + "/lib/cmake/"), d)

    def test_patches_named_in_the_readme_exist(self):
        with open(os.path.join(SHAHEEN, "README.md")) as f:
            named = set(re.findall(r"patches/([A-Za-z0-9._-]+\.patch)", f.read()))
        self.assertTrue(
            {
                "paraview-6.2.1-blocksort.patch",
                "paraview-6.2.1-blocksort-v1.patch",
                "conduit-0.9.9-write-mesh-local-index.patch",
                "ascent-0.9.6-local-mesh-index.patch",
            }
            <= named
        )
        for p in named:
            self.assertTrue(os.path.isfile(os.path.join(SHAHEEN, "patches", p)), p)


class PatchesByteExact(unittest.TestCase):
    """The patches are applied byte for byte and their sha256 is recorded in
    each build's provenance; an editor or whitespace hook that strips the
    lone-space context lines changes the hash and breaks the hunks (29 Nov
    2026: end-of-file-fixer did, hence the exclude in .pre-commit-config).
    A patch stays here as long as an install built from it is in use, so the
    install the generator names can always be rebuilt from this tree."""

    SHA256 = {
        "ascent-0.9.6-local-mesh-index.patch": "930ee38cb97ebc86eed9cfe3893eb8eb9557626dfed099f5d8f935b612e529c8",
        "conduit-0.9.9-write-mesh-local-index.patch": "17413df826659551b63d53641d471fa59e7b91183ec31aed54a24c7d38e507d6",
        "paraview-6.2.1-blocksort.patch": "2ad289ac3561cd8ca91b96832bcdc15dd61ba739937ff1d480468e945e56265b",
        "paraview-6.2.1-blocksort-v1.patch": "31c26196258d2f8533a4a7920f5352d5a541605878ae6b0c8292739f2ba8b911",
    }

    # ParaView install (software/<name>/install) -> the patch it was built
    # from; None for the stock build, which needs none
    PARAVIEW_INSTALL_PATCH = {
        "paraview-6.2.1-gcc13-build": None,
        "paraview-6.2.1-gcc13-blocksort-build": "paraview-6.2.1-blocksort-v1.patch",
        "paraview-6.2.1-gcc13-blocksort2-build": "paraview-6.2.1-blocksort.patch",
    }

    def test_patches_match_the_builds(self):
        import hashlib

        for name, want in self.SHA256.items():
            with open(os.path.join(SHAHEEN, "patches", name), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), want, name)

    def test_generator_paraview_install_has_its_patch_here(self):
        with open(GENERATOR) as f:
            m = re.search(
                r'^CATALYST_LIB_PATH = "(.*)/install/lib/catalyst"$', f.read(), re.M
            )
        self.assertIsNotNone(m)
        install = os.path.basename(m.group(1))
        self.assertIn(install, self.PARAVIEW_INSTALL_PATCH)
        patch = self.PARAVIEW_INSTALL_PATCH[install]
        if patch is None:
            return
        self.assertIn(patch, self.SHA256)
        self.assertTrue(os.path.isfile(os.path.join(SHAHEEN, "patches", patch)), patch)


class CatalystTimersBlockSort(unittest.TestCase):
    """The patched ParaView logs each ordered-compositing sort as one
    vtkLogger scope; catalyst_timers.py sums them per step as block_sort."""

    def test_block_sort_scopes_are_summed_per_step(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "catalyst_timers",
            os.path.join(SHAHEEN, "2026-WOIV-scripts", "catalyst_timers.py"),
        )
        ct = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ct)
        self.assertIn("block_sort", ct.TIMERS)
        log = "\n".join(
            [
                "(   1.0s) [main] vtkSMProxy.cxx:1   INFO| 'timestep' set to 7",
                "(   1.1s) [main] vtkBlockSortHelper.h:1   INFO| . . } 0.004 s: vtkBlockSortHelper::Sort",
                "(   1.2s) [main] vtkBlockSortHelper.h:1   INFO| . . } 0.002 s: vtkBlockSortHelper::Sort",
                "(   1.3s) [main] vtkIceTCompositePass.cxx:1   INFO| . } 2.500 s: "
                "vtkIceTCompositePass (0x1): Render",
            ]
        )
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "rank_00000.log")
            with open(path, "w") as f:
                f.write(log + "\n")
            steps = ct.parse(path)
        self.assertAlmostEqual(steps[7]["block_sort"], 0.006)
        self.assertAlmostEqual(steps[7]["icet_pass"], 2.5)


class AuditRuns(unittest.TestCase):
    def test_killed_run_with_partial_csvs_is_not_a_success(self):
        # A killed job prints no "Run exit status", but its reduction (held
        # until the job ends) still writes partial CSVs.
        sys.path.insert(0, AUDIT_DIR)
        try:
            import audit_runs
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as t:
            for run_id, status in (
                ("paper2_weak_N0008_adios_data_r01", None),
                ("paper2_weak_N0008_adios_data_r02", 0),
            ):
                d = os.path.join(t, run_id)
                os.makedirs(d)
                with open(os.path.join(d, "slurm-1.out"), "w") as f:
                    f.write("PHASE run_start 1\n")
                    if status is not None:
                        f.write(f"Run exit status: {status}\n")
                open(os.path.join(t, f"{run_id}_writer.csv"), "w").close()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                audit_runs.audit_runs(t)
            self.assertIn("SUMMARY: 1 Successful", buf.getvalue())


class CountersRepeat(unittest.TestCase):
    """--counters (#254): one more repeat with perf and DXT; the timed
    repeats are unchanged."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vv-gen-cnt-")
        bin_dir = os.path.join(cls.tmp, "bin")
        os.makedirs(bin_dir)
        for b in ("gray-scott", "analysis-reader"):
            write_stub(os.path.join(bin_dir, b), "exit 0")
        cls.scripts = os.path.join(cls.tmp, "scripts")
        args = [
            sys.executable,
            GENERATOR,
            "--repo-path",
            REPO,
            "--bin-path",
            bin_dir,
            "--results-dir",
            os.path.join(cls.tmp, "runs"),
            "--output-dir",
            cls.scripts,
            "--telemetry",
            "--repeats",
            "3",
            "--counters",
        ]
        r = subprocess.run(args, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"generator failed:\n{r.stdout}\n{r.stderr}")
        cls.no_tel = subprocess.run(
            [a for a in args if a != "--telemetry"], capture_output=True, text=True
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def job(self, run_id):
        with open(os.path.join(self.scripts, run_id + ".sbat")) as f:
            return f.read()

    def test_only_the_extra_repeat_carries_counters(self):
        base = "paper2_strong_N0256_catalyst_render"
        for k in (1, 2, 3):
            s = self.job(f"{base}_r{k:02d}")
            self.assertNotIn("perf_rank_wrap.sh", s)
            self.assertNotIn("DXT_ENABLE_IO_TRACE", s)
        s = self.job(f"{base}_r04")
        self.assertIn("    $GS_SCRIPTS/perf_rank_wrap.sh $EXE_SIM \\\n", s)
        self.assertIn("export DXT_ENABLE_IO_TRACE=1\n", s)
        self.assertIn("--extra counters=on", s)
        with open(os.path.join(self.tmp, "runs", f"{base}_r04", "settings.json")) as f:
            self.assertTrue(json.load(f)["counters"])
        with open(os.path.join(self.tmp, "runs", f"{base}_r01", "settings.json")) as f:
            self.assertNotIn("counters", json.load(f))
        # the counter files are kept when the tar fails
        self.assertIn(
            "tar -cf $TEL/counters/\\$(hostname -s).tar -C \\$d . && rm -rf \\$d", s
        )
        # collected after the preload is gone, from every node
        self.assertLess(s.index("unset LD_PRELOAD"), s.index("tar -cf $TEL/counters/"))
        self.assertEqual(
            subprocess.run(["bash", "-n"], input=s, text=True).returncode, 0
        )

    def test_collection_skips_a_counters_dir_that_is_not_ours(self):
        # A /tmp/gs-counters-<job> symlink made by someone else must not be
        # archived into the run's telemetry (CodeRabbit on #262).
        s = self.job("paper2_strong_N0256_catalyst_render_r04")
        cmd = re.search(r'(bash -c "d=/tmp/gs-counters-.*?") \\\n', s).group(1)
        job = f"t262col{os.getpid()}"
        link = f"/tmp/gs-counters-{job}"
        tel = os.path.join(self.tmp, "tel-col")
        target = os.path.join(self.tmp, "planted")
        os.makedirs(os.path.join(tel, "counters"), exist_ok=True)
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, "x.csv"), "w") as f:
            f.write("planted\n")
        try:
            os.symlink(target, link)
            env = dict(os.environ, TEL=tel, SLURM_JOB_ID=job)
            r = subprocess.run(["bash", "-c", cmd], env=env)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(os.listdir(os.path.join(tel, "counters")), [])
            self.assertTrue(os.path.exists(os.path.join(target, "x.csv")))
        finally:
            if os.path.islink(link):
                os.unlink(link)

    def test_in_transit_reader_is_wrapped_too(self):
        ids = [
            os.path.basename(p)[:-5]
            for p in glob.glob(os.path.join(self.scripts, "*_r04.sbat"))
        ]
        transit = [i for i in ids if "transit" in i]
        self.assertTrue(transit)
        for i in transit[:5]:
            self.assertIn("$GS_SCRIPTS/perf_rank_wrap.sh $EXE_STAGE", self.job(i))

    def test_inline_timers_only_with_telemetry(self):
        sys.path.insert(0, os.path.join(SHAHEEN, "2026-WOIV-scripts"))
        import generate_experiments as ge

        exp = {"paper": "paper2", "type": "inline", "backend": "catalyst"}
        self.assertNotIn("GS_CATALYST_TIMERS", ge.inline_viz_env(exp))
        self.assertIn("GS_CATALYST_TIMERS_RANKS=0", ge.inline_viz_env(exp, True))

    def test_a_counters_repeat_is_not_regenerated_as_timed(self):
        # r04 holds perf and DXT measurements; a generation with --repeats 4
        # and no --counters must not turn it into a timed repeat.
        args = [
            sys.executable,
            GENERATOR,
            "--repo-path",
            REPO,
            "--bin-path",
            os.path.join(self.tmp, "bin"),
            "--results-dir",
            os.path.join(self.tmp, "runs"),
            "--output-dir",
            os.path.join(self.tmp, "scripts2"),
            "--telemetry",
            "--repeats",
            "4",
        ]
        r = subprocess.run(args, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("counters", r.stdout + r.stderr)

    def test_reduction_clears_the_old_split_before_parsing(self):
        r = open(
            glob.glob(os.path.join(self.tmp, "runs", "*_r04", "reduce.sbat"))[0]
        ).read()
        clear = r.index(
            'rm -f "$out.total.txt" "$out.parse-failed.txt" "$out.by_program.json"'
        )
        self.assertLess(clear, r.index('darshan-parser" --total'))
        self.assertIn("--expect gray-scott=", r)
        # summarized even when no node's counters arrived (every rank missing)
        self.assertIn('[ -d $TEL/counters ] || [ "1" = 1 ]', r)

    def test_no_idle_baseline_still_waits_for_the_samplers(self):
        # --idle-baseline-s 0 drops the idle span, not the wait: without it
        # the samplers can start after PHASE run_start and the run has no
        # phase energy (CodeRabbit on #262).
        out = os.path.join(self.tmp, "scripts-noidle")
        r = subprocess.run(
            [
                sys.executable,
                GENERATOR,
                "--repo-path",
                REPO,
                "--bin-path",
                os.path.join(self.tmp, "bin"),
                "--results-dir",
                os.path.join(self.tmp, "runs-noidle"),
                "--output-dir",
                out,
                "--telemetry",
                "--idle-baseline-s",
                "0",
                "--repeats-always-suffix",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        s = open(os.path.join(out, "paper2_weak_N0008_catalyst_render_r01.sbat")).read()
        wait = s.index('[ "${n:-0}" -ge "$SLURM_NNODES" ] && break')
        self.assertLess(s.index("node_sampler.sh $TEL/nodes"), wait)
        self.assertLess(wait, s.index("PHASE run_start"))
        self.assertNotIn("PHASE idle_start", s)

    def test_counters_need_telemetry(self):
        self.assertNotEqual(self.no_tel.returncode, 0)
        self.assertIn("--counters needs --telemetry", self.no_tel.stderr)


class StagedInlineAndFixedAddresses(unittest.TestCase):
    """--catalyst-stage-inline and --fixed-addresses (28 Dec 2026): ParaView
    from node-local disk for inline Catalyst, and no address randomization."""

    BASE = "paper2_strong_N0256_catalyst_render_r01"
    TRANSIT = "paper2_transit_small_N0064_catalyst_render_r01"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vv-gen-stage-")
        cls.bin = os.path.join(cls.tmp, "bin")
        os.makedirs(cls.bin)
        for b in ("gray-scott", "analysis-reader"):
            write_stub(os.path.join(cls.bin, b), "exit 0")
        # The generator with a small tarball instead of Shaheen's install, and
        # a readelf that reports what each program was linked with.
        pv = os.path.join(cls.tmp, "pv-build", "install", "lib", "catalyst")
        os.makedirs(pv)
        tarball = os.path.join(cls.tmp, "pv-build-lib.tar")
        with open(tarball, "wb") as f:
            f.write(b"stage")
        with open(tarball + ".sha256", "w") as f:
            f.write(hashlib.sha256(b"stage").hexdigest() + "  pv-build-lib.tar\n")
        cls.generator = os.path.join(cls.tmp, "gen", "generate_experiments.py")
        shutil.copytree(os.path.dirname(GENERATOR), os.path.dirname(cls.generator))
        with open(GENERATOR) as f:
            text, n = re.subn(
                r'(?m)^CATALYST_LIB_PATH = ".*"$',
                f'CATALYST_LIB_PATH = "{pv}"',
                f.read(),
            )
        assert n == 1
        with open(cls.generator, "w") as f:
            f.write(text)
        os.makedirs(os.path.join(cls.tmp, "path"))
        write_stub(
            os.path.join(cls.tmp, "path", "readelf"),
            'case "$2" in */gray-scott) echo "(${SIM_TAG:-RUNPATH})";; *) echo "(RUNPATH)";; esac',
        )
        cls.both = cls.generate(
            "both",
            "--catalyst-stage",
            "tar",
            "--catalyst-stage-inline",
            "--fixed-addresses",
            "--counters",
        )
        if cls.both.returncode != 0:
            raise RuntimeError(
                f"generator failed:\n{cls.both.stdout}\n{cls.both.stderr}"
            )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def generate(cls, name, *flags, **env):
        path = os.path.join(cls.tmp, "path") + os.pathsep + os.environ["PATH"]
        return subprocess.run(
            [sys.executable, cls.generator, "--repo-path", REPO, "--bin-path", cls.bin]
            + ["--results-dir", os.path.join(cls.tmp, name, "runs")]
            + ["--output-dir", os.path.join(cls.tmp, name, "scripts")]
            + ["--telemetry", "--repeats", "3"]
            + list(flags),
            capture_output=True,
            text=True,
            env=dict(os.environ, PATH=path, **env),
        )

    def job(self, run_id, name="both"):
        with open(os.path.join(self.tmp, name, "scripts", run_id + ".sbat")) as f:
            return f.read()

    def settings(self, run_id, name="both"):
        path = os.path.join(self.tmp, name, "runs", run_id, "settings.json")
        with open(path) as f:
            return json.load(f)

    def test_inline_catalyst_is_staged_on_every_node(self):
        s = self.job(self.BASE)
        self.assertIn("STAGE_NODELIST=$SLURM_JOB_NODELIST\n", s)
        self.assertIn("--nodes=256 --nodelist=$STAGE_NODELIST --ntasks=256", s)
        self.assertRegex(
            s,
            r"(?m)^    env CATALYST_IMPLEMENTATION_PREFER_ENV=1 .*"
            r"LD_LIBRARY_PATH=\S+/lib:\$LD_LIBRARY_PATH \\\n    .*\$EXE_SIM \\$",
        )
        self.assertIn("ldd $EXE_SIM\n", s)
        self.assertNotIn("ldd $EXE_STAGE\n", s)
        # Copied before the run's clock starts, removed after the run.
        self.assertLess(s.index("PHASE stage_end"), s.index("PHASE run_start"))
        self.assertLess(
            s.index("PHASE run_end"),
            s.index('on every staged node"'),
        )
        self.assertTrue(self.settings(self.BASE)["catalyst_stage"]["enabled"])
        self.assertEqual(
            subprocess.run(["bash", "-n"], input=s, text=True).returncode, 0
        )

    def test_auto_sends_a_large_inline_run_by_sbcast_to_every_node(self):
        r = self.generate("auto", "--catalyst-stage", "auto", "--catalyst-stage-inline")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = self.job(self.BASE, "auto")
        self.assertEqual(
            self.settings(self.BASE, "auto")["catalyst_stage"]["method"], "sbcast"
        )
        self.assertIn("sbcast --jobid=$SLURM_JOB_ID.$(cat $STEP_FILE) -f", s)
        # Every staging step but the one-node ldd runs on all 256 nodes.
        steps = re.findall(r"srun [^\n]*--nodelist=\$STAGE_NODELIST[^\n]*", s)
        self.assertGreaterEqual(len(steps), 4)
        for step in steps:
            self.assertIn("--nodes=256 ", step)
            self.assertIn("--ntasks=256 ", step)
        self.assertEqual(
            subprocess.run(["bash", "-n"], input=s, text=True).returncode, 0
        )
        small = "paper2_weak_N0008_catalyst_render_r01"
        self.assertEqual(
            self.settings(small, "auto")["catalyst_stage"]["method"], "tar"
        )

    def test_only_catalyst_runs_are_staged(self):
        for run in ("baseline", "ascent_render"):
            run_id = f"paper2_strong_N0256_{run}_r01"
            self.assertNotIn("PHASE stage_start", self.job(run_id))
            self.assertFalse(self.settings(run_id)["catalyst_stage"]["enabled"])

    def test_both_programs_start_with_fixed_addresses(self):
        s = self.job(self.TRANSIT)
        self.assertIn("    setarch x86_64 -R $EXE_SIM \\\n", s)
        self.assertIn("    setarch x86_64 -R $EXE_STAGE \\\n", s)
        self.assertIn("--extra fixed_addresses=on", s)
        self.assertTrue(self.settings(self.TRANSIT)["fixed_addresses"])
        # The two-step launch has a template of its own.
        s = self.job("xport_transit_rdma_steps_f016_N0008_S004_catalyst_render_r01")
        self.assertIn("    setarch x86_64 -R $EXE_SIM \\\n", s)
        self.assertIn("    setarch x86_64 -R $EXE_STAGE \\\n", s)
        inits = glob.glob(os.path.join(self.tmp, "both", "scripts", "init_*.sbat"))
        self.assertTrue(inits)
        for path in inits:
            with open(path) as f:
                self.assertNotIn("setarch", f.read())
        # Outside the perf wrapper, which is a bash script of its own.
        self.assertIn(
            "    setarch x86_64 -R $GS_SCRIPTS/perf_rank_wrap.sh $EXE_SIM \\\n",
            self.job("paper2_strong_N0256_baseline_r04"),
        )

    def test_paper1_jobs_stay_as_run(self):
        jobs = glob.glob(os.path.join(self.tmp, "both", "scripts", "paper1_*.sbat"))
        self.assertTrue(jobs)
        for path in jobs:
            with open(path) as f:
                s = f.read()
            self.assertNotIn("setarch", s)
            self.assertNotIn("PHASE stage_start", s)

    def test_fixed_and_random_address_repeats_never_share_a_results_dir(self):
        stage = ("--catalyst-stage", "tar", "--catalyst-stage-inline")
        only = os.path.join(self.tmp, "only.txt")
        with open(only, "w") as f:
            f.write("paper2_strong_N0256_baseline_r01\n")
        flags = stage + ("--only-runs", only)
        first = self.generate("mix", *flags, "--fixed-addresses")
        self.assertEqual(first.returncode, 0, first.stderr)
        again = self.generate("mix", *flags, "--fixed-addresses")
        self.assertEqual(again.returncode, 0, again.stderr)
        # Neither the same run nor another repeat of it.
        for run in ("_r01", "_r02"):
            with open(only, "w") as f:
                f.write(f"paper2_strong_N0256_baseline{run}\n")
            r = self.generate("mix", *flags)
            self.assertNotEqual(r.returncode, 0, run)
            self.assertIn("fixed_addresses", r.stdout + r.stderr)
        r = self.generate("mix", *flags, "--fixed-addresses")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_runs_the_corpus_groups_are_checked_together(self):
        # As corpus_index.py groups them: an old repeat whose settings lack
        # repeat_of, and a run made without --repeats.
        only = os.path.join(self.tmp, "only-group.txt")
        config = "paper2_strong_N0256_baseline"
        for case, first in (("norepeatof", config + "_r01"), ("single", config)):
            run = os.path.join(self.tmp, case, "runs", first)
            os.makedirs(run)
            with open(os.path.join(run, "settings.json"), "w") as f:
                json.dump({"L": 4096}, f)
            with open(only, "w") as f:
                f.write(config + "_r02\n")
            r = self.generate(case, "--only-runs", only, "--fixed-addresses")
            self.assertNotEqual(r.returncode, 0, case)
            self.assertIn("fixed_addresses", r.stderr)
            r = self.generate(case, "--only-runs", only)
            self.assertEqual(r.returncode, 0, r.stderr)
        # A damaged settings.json is named, not a bare traceback.
        with open(os.path.join(run, "settings.json"), "w") as f:
            f.write("{")
        r = self.generate(case, "--only-runs", only)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot be parsed", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_a_staged_repeat_never_joins_unstaged_ones(self):
        only = os.path.join(self.tmp, "only-stage.txt")
        for run, flags, ok in (
            ("_r01", (), True),
            ("_r02", ("--catalyst-stage", "tar"), False),
            ("_r02", (), True),
        ):
            with open(only, "w") as f:
                f.write(f"paper2_transit_small_N0064_catalyst_render{run}\n")
            r = self.generate("mixstage", "--only-runs", only, *flags)
            self.assertEqual(r.returncode == 0, ok, r.stderr)
            if not ok:
                self.assertIn("catalyst_stage", r.stderr)

    def test_inline_needs_its_own_option_and_a_runpath(self):
        r = self.generate("transit", "--catalyst-stage", "tar", SIM_TAG="RPATH")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("PHASE stage_start", self.job(self.BASE, "transit"))
        self.assertIn("PHASE stage_start", self.job(self.TRANSIT, "transit"))
        self.assertNotIn("setarch", self.job(self.TRANSIT, "transit"))
        self.assertNotIn("fixed_addresses", self.settings(self.TRANSIT, "transit"))
        r = self.generate(
            "rpath",
            "--catalyst-stage",
            "tar",
            "--catalyst-stage-inline",
            SIM_TAG="RPATH",
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("-DGS_SIM_RUNPATH=ON", r.stderr)
        r = self.generate("alone", "--catalyst-stage-inline")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs --catalyst-stage", r.stderr)


if __name__ == "__main__":
    unittest.main()
