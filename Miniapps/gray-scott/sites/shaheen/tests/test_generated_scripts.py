#!/usr/bin/env python3
"""Tests for the Shaheen experiment generator (generate_experiments.py).

Each test pins down a failure the November 2026 Paper 2 sweep hit on Shaheen
III, so it cannot come back unnoticed (sites/shaheen/README.md has the
measurements). The generator runs once, into a temporary directory, with stub
binaries and the sweep's own flags (--telemetry --repeats 3; --catalyst-stage
needs a real build and is left out). No Slurm is needed: sbatch and squeue
are stubbed where a script calls them.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_generated_scripts.py

The two-step launch tests send signals: on a machine you use, run them in a
private PID namespace (bwrap --unshare-pid, AGENTS.md).
"""
import contextlib
import csv
import glob
import hashlib
import io
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SHAHEEN = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(SHAHEEN, "..", "..", "..", ".."))
GENERATOR = os.path.join(SHAHEEN, "2026-WOIV-scripts", "generate_experiments.py")
SLEEP = shutil.which("sleep")  # the real one: a stub logs the scripts' own
AUDIT_DIR = os.path.join(SHAHEEN, "large-runs")
sys.path.insert(0, HERE)
import late_read  # noqa: E402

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

    def run_two_steps(self, sim, reader, preload=None):
        """Run a two-step job's launch lines with stand-ins for the steps.

        Both steps get a second to end before the script looks at them.
        Returns (exit status, output, seconds). Fails if the script's own
        waiting starts `sleep` or keeps a core busy: it runs beside ranks.
        """
        job = next(j for j in self.jobs if "_steps_" in os.path.basename(j))
        script = self.read(job)
        end = "( exit $(( SIM_RC != 0 ? SIM_RC : STAGE_RC )) )\n"
        start = min(
            script.index(x) for x in ("exec 9<> <(:)\n", "srun --network=job_vni")
        )
        launch = script[start : script.index(end) + len(end)]
        self.assertEqual(launch.count("STAGE_PID=$!\n"), 1)
        # Whatever this machine's Bash does with it.
        self.assertNotRegex(launch, r"(?m)^\s*wait -n")
        launch = launch.replace("STAGE_PID=$!\n", f"STAGE_PID=$!\n{SLEEP} 1\n")
        bin_dir = tempfile.mkdtemp(dir=self.tmp)
        write_stub(
            os.path.join(bin_dir, "srun"),
            f'case "$*" in *sim-exe*) {sim};; *) {reader};; esac',
        )
        slept = os.path.join(bin_dir, "slept")
        write_stub(os.path.join(bin_dir, "sleep"), f'touch {slept}; exec {SLEEP} "$@"')
        env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"])
        env.update(EXE_SIM="sim-exe", EXE_STAGE="reader-exe", OUTPUT_DIR=bin_dir)
        if preload:
            env["LD_PRELOAD"] = preload
        path = os.path.join(bin_dir, "launch.sh")
        with open(path, "w") as f:
            f.write(launch)
        cpu0 = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.monotonic()
        r = subprocess.run(
            ["bash", path], env=env, capture_output=True, text=True, timeout=60
        )
        seconds = time.monotonic() - t0
        cpu1 = resource.getrusage(resource.RUSAGE_CHILDREN)
        self.assertFalse(os.path.exists(slept), "the launch started sleep")
        cpu = cpu1.ru_utime + cpu1.ru_stime - cpu0.ru_utime - cpu0.ru_stime
        self.assertLess(cpu, 1, "the launch kept a core busy")
        return r.returncode, r.stdout, seconds

    def test_two_step_launch_stops_the_other_step_after_a_failure(self):
        # `wait -n` missed a step that a signal had ended before the call and
        # waited for the other, which waits for its peer until the time limit.
        long = f"exec {SLEEP} 20"
        for name, sim, reader, status in (
            ("simulation killed", "kill -KILL $$", long, 137),
            ("reader killed", long, "kill -KILL $$", 143),
            ("simulation failed", "exit 3", long, 3),
            ("reader failed", long, "exit 3", 143),
        ):
            with self.subTest(name):
                rc, out, seconds = self.run_two_steps(sim, reader)
                self.assertEqual(rc, status, out)
                self.assertIn("stopping the other step", out)
                self.assertLess(seconds, 15)

    def test_two_step_launch_sees_a_failure_while_both_steps_run(self):
        # Both steps still run when the polling starts (the cases above end
        # one before it): it must notice the later failure, on either side.
        long = f"exec {SLEEP} 20"
        for name, sim, reader, status in (
            ("simulation fails", f"{SLEEP} 3; exit 3", long, 3),
            ("reader fails", long, f"{SLEEP} 3; exit 3", 143),
        ):
            with self.subTest(name):
                rc, out, seconds = self.run_two_steps(sim, reader)
                self.assertEqual(rc, status, out)
                self.assertIn("stopping the other step", out)
                self.assertGreater(seconds, 2.5)
                self.assertLess(seconds, 5.5)  # noticed at once, at 3 s

    @unittest.skipUnless(late_read.GCC, "needs gcc")
    def test_two_step_launch_does_not_hang_on_a_lost_read_timer(self):
        # It polled with `read -t 0.2`; with the timer lost it waited until
        # the job's time limit, also after both steps had ended.
        lib = late_read.build(tempfile.mkdtemp(dir=self.tmp))
        for name, sim, reader, status in (
            ("both succeed", f"{SLEEP} 2", f"{SLEEP} 3", 0),
            ("reader fails", f"exec {SLEEP} 20", f"{SLEEP} 2; exit 3", 143),
        ):
            with self.subTest(name):
                rc, out, seconds = self.run_two_steps(sim, reader, preload=lib)
                self.assertEqual(rc, status, out)
                self.assertLess(seconds, 10)

    def test_two_step_launch_waits_for_both_steps(self):
        for sim, reader, status in (
            ("exit 0", f"{SLEEP} 3", 0),
            (f"{SLEEP} 3", "exit 0", 0),
            ("exit 0", f"{SLEEP} 3; exit 4", 4),
        ):
            with self.subTest(sim=sim, reader=reader):
                rc, out, seconds = self.run_two_steps(sim, reader)
                self.assertEqual(rc, status, out)
                self.assertNotIn("stopping the other step", out)
                self.assertGreater(seconds, 2.5)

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

    def test_ascent_render_runs_log_their_image_times(self):
        # #255: inline and in transit, and only runs that render with Ascent.
        # The path is absolute and names the job.
        line = (
            "export ASCENT_IMAGE_TIMES=$OUTPUT_DIR/ascent_images_$SLURM_JOB_ID.txt\n"
            "if ! : > $ASCENT_IMAGE_TIMES; then\n"
        )
        seen = {True: 0, False: 0}
        for job in self.jobs:
            i = os.path.basename(job)[:-5]
            s = self.read(job)
            renders = not i.startswith("paper1_") and bool(
                re.search(r"_ascent_(?!data)", i)
            )
            with self.subTest(job=i):
                self.assertEqual(line in s, renders)
                self.assertEqual("ASCENT_IMAGE_TIMES" in s, renders)
                if not renders:
                    continue
                seen["transit" in i] += 1
                self.assertLess(s.index(line), s.index("PHASE run_start"))
        self.assertTrue(seen[True] and seen[False], seen)

    def test_a_run_renders_without_its_image_times_file(self):
        # The times are optional: a file that cannot be made (no inodes left)
        # must not stop the render. A requeued job keeps its ID, so an earlier
        # attempt's file that cannot be emptied is removed; only if that fails
        # too does the job stop, or its times would be taken for this run's.
        sys.path.insert(0, os.path.join(SHAHEEN, "2026-WOIV-scripts"))
        import generate_experiments as ge

        script = ge.ASCENT_IMAGE_TIMES + 'echo "RENDER [${ASCENT_IMAGE_TIMES-unset}]"\n'

        def run(out, before=""):
            return subprocess.run(
                ["bash", "-c", before + script],
                env=dict(os.environ, OUTPUT_DIR=out, SLURM_JOB_ID="7"),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
            )

        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "ascent_images_7.txt")
            with open(log, "w") as f:
                f.write("an earlier attempt's times\n")
            r = run(tmp)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn(f"RENDER [{log}]", r.stdout)
            self.assertNotIn("WARNING", r.stdout)
            self.assertEqual(os.path.getsize(log), 0)

            # It cannot be made.
            missing = os.path.join(tmp, "missing")
            r = run(missing)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("RENDER [unset]", r.stdout)
            self.assertIn("WARNING", r.stdout)

            # It cannot be emptied, but it can be removed (noclobber refuses
            # to write to a file that exists).
            with open(log, "w") as f:
                f.write("an earlier attempt's times\n")
            r = run(tmp, "set -o noclobber\n")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("RENDER [unset]", r.stdout)
            self.assertFalse(os.path.exists(log))

            # Neither: rm -f does not remove a directory.
            os.mkdir(log)
            r = run(tmp)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertNotIn("RENDER", r.stdout)
            self.assertIn("JOB ABORTED", r.stdout)

    def test_a_rerun_leaves_the_timers_alone_until_the_reduction_is_done(self):
        # A new job of a run waits for the reduction of the run's earlier job.
        # Until then the timer directories are that reduction's: it reads
        # them, archives them and deletes them. Made or moved earlier, the
        # new job's were deleted or the old job's were lost.
        for job in self.jobs:
            s = self.read(job)
            with self.subTest(job=os.path.basename(job)):
                start = s.index("for i in $(seq 121)")
                wait = s.index("\ndone\n", start)
                self.assertGreater(s.index("for d in reader_timers"), wait)
                for name in ("reader_timers", "catalyst_timers"):
                    self.assertNotIn(name, s[:wait])
                # A data run's reduction deletes data/ too, so it is made (and
                # striped) after the wait as well.
                self.assertNotIn("$OUTPUT_DIR/data", s[:wait])
                self.assertIn(
                    "mkdir -p $OUTPUT_DIR/data\nlfs setstripe -c -1 $OUTPUT_DIR/data\n",
                    s[wait:],
                )
                self.assertLess(
                    s.index("for d in reader_timers"), s.index("PHASE run_start")
                )

    def prepare(self, out, job, extra=""):
        """Run the part of an Ascent render job that prepares its directory."""
        run = next(j for j in self.jobs if re.search(r"/paper2_.*_ascent_iso", j))
        s = self.read(run)
        start = s.index("\ndone\n", s.index("for i in $(seq 121)")) + len("\ndone\n")
        part = s[start : s.index("# Which build made every library")]
        return subprocess.run(
            ["bash", "-c", "lfs() { :; }\n" + extra + part + 'echo "PREPARED"'],
            env=dict(os.environ, OUTPUT_DIR=out, SLURM_JOB_ID=str(job)),
            capture_output=True,
            text=True,
        )

    def test_a_rerun_sets_an_unreduced_jobs_files_aside(self):
        names = ("reader_timers", "catalyst_timers")
        with tempfile.TemporaryDirectory() as out:
            for name in names + ("data",):
                os.mkdir(os.path.join(out, name))
                with open(os.path.join(out, name, "of_job_300"), "w") as f:
                    f.write(name)
            open(os.path.join(out, "data", "old.sst"), "w").close()
            r = self.prepare(out, 400)
            self.assertIn("PREPARED", r.stdout, r.stderr)
            for name in names:
                (kept,) = glob.glob(os.path.join(out, name + ".before400.*"))
                with open(os.path.join(kept, "of_job_300")) as f:
                    self.assertEqual(f.read(), name)
            # An earlier job's contact file would send the reader to a
            # simulation that is gone; its other output is left alone.
            self.assertEqual(os.listdir(os.path.join(out, "data")), ["of_job_300"])

    def test_a_job_stops_when_it_cannot_set_timers_aside(self):
        # Going on would mix the two jobs' timers (CodeRabbit, #293).
        with tempfile.TemporaryDirectory() as out:
            os.mkdir(os.path.join(out, "catalyst_timers"))
            r = self.prepare(out, 400, "mv() { return 1; }\n")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("JOB ABORTED", r.stdout)
            self.assertNotIn("PREPARED", r.stdout)

    def test_each_job_starts_an_image_log_of_its_own(self):
        # The patched Ascent appends. A requeued job keeps its ID: its first
        # try's lines would count every step twice.
        with tempfile.TemporaryDirectory() as out:
            for job in (300, 400):
                with open(os.path.join(out, f"ascent_images_{job}.txt"), "w") as f:
                    f.write("a line\n")
            r = self.prepare(out, 400)
            self.assertIn("PREPARED", r.stdout, r.stderr)
            self.assertEqual(self.read(os.path.join(out, "ascent_images_400.txt")), "")
            self.assertEqual(
                self.read(os.path.join(out, "ascent_images_300.txt")), "a line\n"
            )
            # One that can be neither emptied nor removed stops the job.
            os.remove(os.path.join(out, "ascent_images_400.txt"))
            os.mkdir(os.path.join(out, "ascent_images_400.txt"))
            r = self.prepare(out, 400)
            self.assertEqual(r.returncode, 1)
            self.assertNotIn("PREPARED", r.stdout)

    IMAGE = "ascent_render_iso_000100.png"

    @contextlib.contextmanager
    def ascent_run(self):
        """An Ascent render run's ID, directory and CSV path, cleaned after."""
        i = next(i for i in self.ids if re.search(r"^paper2_.*_ascent_iso", i))
        d = os.path.join(self.runs, i)
        os.makedirs(os.path.join(d, "data"), exist_ok=True)
        try:
            yield i, d, os.path.join(self.runs, i + "_ascent.csv")
        finally:
            shutil.rmtree(os.path.join(d, "data"))
            for p in glob.glob(os.path.join(self.runs, i + "_*")) + glob.glob(
                os.path.join(d, "ascent_images_*")
            ):
                os.remove(p)
            if os.path.exists(os.path.join(d, "run_job.txt")):
                os.remove(os.path.join(d, "run_job.txt"))

    def ran(self, d, job, encode):
        """What a run of this job leaves: its image, and its log unless encode
        is None (a job script from before the logs)."""
        with open(os.path.join(d, "run_job.txt"), "w") as f:
            f.write(f"{job}\n")
        with open(os.path.join(d, "data", self.IMAGE), "w") as f:
            f.write("nine char")
        if encode is not None:
            with open(os.path.join(d, f"ascent_images_{job}.txt"), "w") as f:
                f.write(encode and f"{encode} 0.05 9 data/{self.IMAGE}\n")

    def png_writes(self, out):
        with open(out, newline="") as f:
            return [x["png_write_max"] for x in csv.DictReader(f)]

    def test_reduction_writes_the_ascent_image_times(self):
        for encode, want in (("0.2", "0.250000"), ("", "")):
            with self.subTest(encode=encode), self.ascent_run() as (i, d, out):
                self.ran(d, 100, encode)
                # The same again, however often it is repeated.
                for _ in range(2):
                    r = self.run_reduce(i, 100)
                    self.assertTrue(os.path.exists(out), r.stdout + r.stderr)
                    self.assertEqual(self.png_writes(out), [want])
                # Another job of the run never inherits them.
                self.ran(d, 200, None)
                for _ in range(2):
                    self.run_reduce(i, 200)
                    self.assertFalse(os.path.exists(out))
                self.assertTrue(
                    os.path.exists(os.path.join(d, "ascent_images_100.txt"))
                )

    def test_a_reduction_by_hand_has_to_name_the_job(self):
        # Without RUN_JOB_ID, job 200's measurements were taken for job 100's
        # and replaced its archives (CodeRabbit, #293).
        with self.ascent_run() as (i, d, out):
            self.ran(d, 100, "0.2")
            self.run_reduce(i, 100)
            self.ran(d, 200, "0.4")
            before = sorted(os.listdir(d)), sorted(os.listdir(self.runs))
            r = self.run_reduce(i, "")
            self.assertEqual(r.returncode, 1)
            self.assertIn("RUN_JOB_ID=200 ", r.stdout)
            self.assertEqual(
                (sorted(os.listdir(d)), sorted(os.listdir(self.runs))), before
            )
            self.assertEqual(self.png_writes(out), ["0.250000"])
            # An ID that could not be written (a full quota) is no old run.
            open(os.path.join(d, "run_job.txt"), "w").close()
            r = self.run_reduce(i, "")
            self.assertEqual(r.returncode, 1)
            self.assertIn("job here was unknown", r.stdout)
            # Job 300 took the directory and measured nothing. As the README
            # says: job 200's ID in run_job.txt, then as RUN_JOB_ID.
            for job in (300, 200):
                with open(os.path.join(d, "run_job.txt"), "w") as f:
                    f.write(f"{job}\n")
                r = self.run_reduce(i, "")
                self.assertIn(f"RUN_JOB_ID={job} ", r.stdout)
            for _ in range(2):
                self.run_reduce(i, 200)
                self.assertEqual(self.png_writes(out), ["0.450000"])
            for job in (100, 200):
                log = os.path.join(d, f"ascent_images_{job}.txt")
                self.assertTrue(os.path.getsize(log))

    def test_an_earlier_job_can_be_reduced_again_as_the_readme_says(self):
        # Job 300 measured nothing, but its reduction ran and set job 200's
        # archive aside.
        with self.ascent_run() as (i, d, out):
            meta = os.path.join(self.runs, i + "_reader_metadata.json")
            timers = os.path.join(d, "reader_timers")
            self.ran(d, 200, "0.4")
            os.mkdir(timers)
            with open(os.path.join(timers, "metadata.json"), "w") as f:
                f.write('{"slurm_job_id": "200"}')
            subprocess.run(
                ["tar", "-czf", timers + ".tar.gz", "-C", d, "reader_timers"]
            )
            shutil.rmtree(timers)
            with open(os.path.join(self.runs, i + "_reduced_job.txt"), "w") as f:
                f.write("200\n")
            try:
                for job in (300, 200):
                    with open(os.path.join(d, "run_job.txt"), "w") as f:
                        f.write(f"{job}\n")
                    if job == 200:
                        aside = timers + ".job200.tar.gz"
                        subprocess.run(["tar", "-xzf", aside], cwd=d, check=True)
                    self.run_reduce(i, job)
                    self.assertEqual(os.path.exists(meta), job == 200)
                self.assertEqual(self.png_writes(out), ["0.450000"])
            finally:
                shutil.rmtree(timers, ignore_errors=True)
                for p in glob.glob(timers + "*"):
                    os.remove(p)

    def test_a_run_from_before_run_job_txt_is_reduced_without_an_id(self):
        with self.ascent_run() as (i, d, out):
            r = self.run_reduce(i, "")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("PHASE reduce_end", r.stdout)

    def test_clean_removes_the_image_logs(self):
        # Left behind, a reduction by hand would make a cleaned run's CSV again.
        i = next(i for i in self.ids if re.search(r"^paper2_.*_ascent_iso", i))
        with tempfile.TemporaryDirectory() as t:
            d = os.path.join(t, "runs", i)
            os.makedirs(d)
            os.mkdir(os.path.join(t, "scripts"))
            with open(os.path.join(self.scripts, i + ".sbat")) as f:
                script = f.read().replace(self.runs, os.path.join(t, "runs"))
            with open(os.path.join(t, "scripts", i + ".sbat"), "w") as f:
                f.write(script)
            for name in ("ascent_images_100.txt", "kept.yaml"):
                open(os.path.join(d, name), "w").close()
            clean = os.path.join(os.path.dirname(GENERATOR), "orchestrate.py")
            r = subprocess.run(
                [sys.executable, clean, "--clean"]
                + ["--script-dir", os.path.join(t, "scripts")]
                + ["--results-dir", os.path.join(t, "runs")],
                # No scancel: --clean cancels the run's reductions by name.
                env=dict(os.environ, PATH=t),
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(os.listdir(d), ["kept.yaml"])

    def test_an_older_reduction_does_not_hand_on_the_image_times(self):
        # Job 200 ran and was reduced by scripts from before the image times:
        # they move the owner marker and leave job 100's CSV (CodeRabbit, #293).
        with self.ascent_run() as (i, d, out):
            self.ran(d, 100, "0.2")
            self.run_reduce(i, 100)
            self.ran(d, 200, None)
            with open(os.path.join(self.runs, i + "_reduced_job.txt"), "w") as f:
                f.write("200\n")
            self.run_reduce(i, 200)
            self.assertFalse(os.path.exists(out))

    def test_an_image_log_that_cannot_be_reduced_is_kept(self):
        with self.ascent_run() as (i, d, out):
            self.ran(d, 100, "0.2")
            os.rename(
                os.path.join(d, "data", self.IMAGE), os.path.join(d, "data", "x.png")
            )
            log = os.path.join(d, "ascent_images_100.txt")
            with open(log, "w") as f:
                f.write("0.2 0.05 9 data/no_step.png\n")
            # An earlier job's CSV must not stay in its place either.
            open(out, "w").close()
            r = self.run_reduce(i, 100)
            self.assertIn("ascent_images_100.txt failed", r.stdout)
            self.assertTrue(os.path.getsize(log))
            self.assertFalse(os.path.exists(out))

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
                "ascent-0.9.6-image-times.patch",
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
        "ascent-0.9.6-image-times.patch": "e3da754d9df2af1519be1a46eb3feb08c94fb44ccf4a44bb4b660be1e24defe6",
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


class AscentImageTimes(unittest.TestCase):
    """ascent_timers.py: the image write apart from the render, from the
    patched Ascent's log (patches/ascent-0.9.6-image-times.patch)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(SHAHEEN, "2026-WOIV-scripts"))
        import ascent_timers

        cls.at = ascent_timers

    def reduce(self, log, images):
        """The reducer's rows for a log's text (None: no file) and images,
        each as large as its last line in the log says, or {name: size}."""
        if not isinstance(images, dict):
            sizes = {
                m[2]: int(m[1])
                for m in re.finditer(r" (\d+) (?:.*/)?(.+\.png)\n", log or "")
            }
            images = {name: sizes.get(name, 0) for name in images}
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "data")
            os.makedirs(data)
            for name, size in images.items():
                with open(os.path.join(data, name), "w") as f:
                    f.write("x" * size)
            path = os.path.join(d, "images.txt")
            if log is not None:
                with open(path, "w") as f:
                    f.write(log)
            out = os.path.join(d, "out.csv")
            r = subprocess.run(
                [sys.executable, self.at.__file__, path, data, out],
                capture_output=True,
                text=True,
            )
            if not os.path.exists(out):
                return r, None
            with open(out, newline="") as f:
                return r, list(csv.DictReader(f))

    def test_encode_and_write_are_png_write(self):
        r, rows = self.reduce(
            "0.200000 0.050000 1000 data/ascent_render_iso_000100.png\n"
            "0.300000 0.010000 2000 /a b/ascent_render_iso_000200.png\n",
            ["ascent_render_iso_000100.png", "ascent_render_iso_000200.png"],
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x["step"] for x in rows], ["100", "200"])
        self.assertEqual([x["png_write_max"] for x in rows], ["0.250000", "0.310000"])
        self.assertEqual([x["png_write_mean"] for x in rows], ["0.250000", "0.310000"])
        self.assertEqual([x["png_bytes"] for x in rows], ["1000", "2000"])
        self.assertEqual([x["ranks"] for x in rows], ["1", "1"])
        self.assertEqual([x["png_encode"] for x in rows], ["0.200000", "0.300000"])
        self.assertEqual([x["png_file"] for x in rows], ["0.050000", "0.010000"])

    def test_images_with_no_time_are_named_not_blamed_on_the_patch(self):
        # Devil Ray's extracts save through an encoder of their own, which the
        # patch does not time: the log is there, so the patch is too.
        r, rows = self.reduce(
            "0.1 0.1 10 data/scene_000100.png\n",
            ["scene_000100.png", "dray_000100.png"],
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((rows[0]["png_write_max"], rows[0]["images"]), ("", "2"))
        self.assertNotIn("no image-times patch", r.stdout)
        self.assertIn("dray_000100.png", r.stdout)

    def test_an_image_cut_short_has_no_time(self):
        # Ascent's lodepng reports no error when fwrite or fclose fails.
        r, rows = self.reduce(
            "0.1 0.1 10 a_000100.png\n0.1 0.1 10 a_000200.png\n",
            {"a_000100.png": 4, "a_000200.png": 10},
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x["png_write_max"] for x in rows], ["", "0.200000"])
        self.assertEqual([x["images"] for x in rows], ["1", "1"])
        self.assertIn("1 images are not the size", r.stdout)
        self.assertIn("a_000100.png", r.stdout)
        self.assertNotIn("have no time", r.stdout)

    def test_an_image_saved_twice_counts_twice(self):
        # Its times and bytes are both saves', so images is too. The file on
        # disk is the last one.
        r, rows = self.reduce(
            "0.1 0.1 10 a_000100.png\n0.1 0.1 12 a_000100.png\n",
            {"a_000100.png": 12},
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((rows[0]["images"], rows[0]["png_bytes"]), ("2", "22"))

    def test_an_unpatched_ascent_records_null_never_zero(self):
        images = ["ascent_render_iso_000100.png", "ascent_render_iso_000200.png"]
        for log in (None, ""):
            with self.subTest(log=log):
                r, rows = self.reduce(log, images)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual([x["step"] for x in rows], ["100", "200"])
                for row in rows:
                    self.assertEqual(row["ranks"], "0")
                    for name in ("png_write_mean", "png_write_max", "png_encode"):
                        self.assertEqual(row[name], "")
                    self.assertEqual((row["png_file"], row["png_bytes"]), ("", ""))
                self.assertIn("no image-times patch", r.stdout)

    def test_images_of_a_step_are_summed_or_the_step_is_null(self):
        images = ["a_000100.png", "b_000100.png", "a_000200.png", "b_000200.png"]
        r, rows = self.reduce(
            "0.1 0.1 10 data/a_000100.png\n0.2 0.2 20 data/b_000100.png\n"
            "0.1 0.1 10 data/a_000200.png\n0.2 0.",  # killed while writing
            images,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(rows[0]["png_write_max"], "0.600000")
        self.assertEqual((rows[0]["images"], rows[0]["png_bytes"]), ("2", "30"))
        self.assertEqual((rows[1]["png_write_max"], rows[1]["images"]), ("", "2"))

    def test_rover_names_end_in_the_energy_group(self):
        self.assertEqual(self.at.step_of("xray_000300_0.png"), 300)
        self.assertEqual(self.at.step_of("run_2_000300.png"), 300)
        self.assertEqual(self.at.step_of("x_1234567.png"), 1234567)
        self.assertIsNone(self.at.step_of("logo.png"))

    def test_nothing_to_report_is_an_error(self):
        r, rows = self.reduce(None, ["logo.png"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(rows)


class AscentPatches(unittest.TestCase):
    """build-ascent.sh applies and records both patches; run here on a small
    git tree with patches of the same names."""

    def setUp(self):
        with open(os.path.join(SHAHEEN, "build-ascent.sh")) as f:
            self.script = f.read()

    def apply(self, patch, before=("a\n", "b\n")):
        """The script's own patch lines on a tree holding files 1 and 2."""
        start = self.script.index("PATCHES=()")
        lines = self.script[start : self.script.index("\ndone\n", start) + 6]
        with tempfile.TemporaryDirectory() as d:
            src, patches = os.path.join(d, "src"), os.path.join(d, "patches")
            os.makedirs(src)
            os.makedirs(patches)
            for name, text in zip("12", before):
                with open(os.path.join(src, name), "w") as f:
                    f.write(text)
            for name, old, file in (
                ("local-mesh-index", "a", "1"),
                ("image-times", "b", "2"),
            ):
                with open(f"{patches}/ascent-0.9.6-{name}.patch", "w") as f:
                    f.write(
                        f"--- a/{file}\n+++ b/{file}\n@@ -1 +1 @@\n-{old}\n+{old}{old}\n"
                    )
            subprocess.run(["git", "init", "-q", src], check=True)
            r = subprocess.run(
                [
                    "bash",
                    "-c",
                    'set -eu\nbp_die() { echo "$1"; exit 1; }\n'
                    + lines
                    + 'echo "RECORDED ${PATCHES[*]}"',
                ],
                env=dict(os.environ, HERE=d, SRC=src, PATCH=str(patch)),
                capture_output=True,
                text=True,
            )
            after = [open(os.path.join(src, n)).read() for n in "12"]
            return r, tuple(after)

    def test_both_are_applied_once(self):
        both = ("aa\n", "bb\n")
        for before in (("a\n", "b\n"), ("aa\n", "b\n"), both):
            with self.subTest(before=before):
                r, after = self.apply(1, before)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(after, both)
                self.assertRegex(r.stdout, "RECORDED .*mesh-index.* .*image-times")

    def test_no_patch_applies_neither(self):
        r, after = self.apply(0)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(after, ("a\n", "b\n"))
        self.assertIn("RECORDED \n", r.stdout)

    def test_no_patch_refuses_a_tree_that_has_one(self):
        # $SRC may be left from an earlier build (CodeRabbit, #293).
        for before in (("aa\n", "b\n"), ("a\n", "bb\n")):
            with self.subTest(before=before):
                r, after = self.apply(0, before)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("--no-patch, but", r.stdout)
                self.assertEqual(after, before)

    def test_a_tree_neither_fits_stops_the_build(self):
        r, _ = self.apply(1, ("a\n", "x\n"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("image-times.patch neither applies", r.stdout)

    def test_both_are_recorded(self):
        self.assertIn('patch="${PATCHES[*]}"', self.script)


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
            r"LD_LIBRARY_PATH=\S+/lib\S* \\\n    .*\$EXE_SIM \\$",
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

    def test_an_unset_library_path_adds_no_empty_entry(self):
        # The loader reads an empty entry as the current directory (#308).
        found = 0
        for run_id in (self.BASE, self.TRANSIT):
            values = re.findall(
                r"(?<![\w|])LD_LIBRARY_PATH=(\"[^\"\n]*\"|\S+)", self.job(run_id)
            )
            # The job's export, the program's environment, the recorded ldd.
            self.assertEqual(len(values), 3, values)
            found += len(values)
            for value in values:
                for old, end in (("", ""), ("/opt/x:/opt/y", ":/opt/x:/opt/y")):
                    script = f"CATALYST_STAGE_DIR=/tmp/s SLURM_JOB_ID=1; echo {value}"
                    env = {"PATH": os.environ["PATH"]}
                    if old:
                        env["LD_LIBRARY_PATH"] = old
                    out = subprocess.run(
                        ["bash", "-uc" if old else "-c", script],
                        env=env,
                        capture_output=True,
                        text=True,
                    ).stdout.strip()
                    self.assertRegex(out, r"/lib" + re.escape(end) + "$")
                    self.assertNotIn("", out.split(":"), value)
        self.assertEqual(found, 6)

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
