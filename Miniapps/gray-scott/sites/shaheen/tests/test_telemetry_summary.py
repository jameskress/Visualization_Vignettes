#!/usr/bin/env python3
"""Tests for the extended node sampler and its summary (#254).

* The sampler's per-step cgroup files sit in nodes/cgroup/, so the
  summary's nodes/*.csv still finds one file per node. The 8 Dec 2026
  prototype wrote <host>.steps.csv beside <host>.csv, and the summary would
  have counted every one of them as another node.
* Energy per phase comes from each node's cumulative counter interpolated
  at the PHASE marker times, and only when every allocated node covers both.
* Per step memory and CPU come from the cgroup files.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_telemetry_summary.py
"""
import contextlib
import csv
import io
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "2026-WOIV-scripts")
sys.path.insert(0, HERE)
sys.path.insert(0, SCRIPTS)
import corpus_index  # noqa: E402
import darshan_by_program as dbp  # noqa: E402
import late_read  # noqa: E402
import summarize_counters as sc  # noqa: E402
import summarize_telemetry as st  # noqa: E402

SAMPLER = os.path.join(SCRIPTS, "node_sampler.sh")
WRAP = os.path.join(SCRIPTS, "perf_rank_wrap.sh")


def write_csv(path, header, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


class SamplerLayout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_cgroup_files_are_not_nodes(self):
        t = self.tmp
        pm, nic, cg = (os.path.join(t, d) for d in ("pm", "nic", "cg"))
        for d in (pm, nic, os.path.join(cg, "step_0", "user", "task_0")):
            os.makedirs(d)
        for k, v in (("power", "300 W"), ("energy", "1000 J")):
            with open(os.path.join(pm, k), "w") as f:
                f.write(v + "\n")
        with open(os.path.join(nic, "hni_pause_sent"), "w") as f:
            f.write("5@123\n")
        step = os.path.join(cg, "step_0")
        for name, text in (
            ("memory.current", "4096\n"),
            ("memory.stat", "anon 1000\nfile 2000\nkernel 3\nshmem 50\n"),
            ("cpu.stat", "usage_usec 777\nuser_usec 700\n"),
            ("user/task_0/memory.peak", "9999\n"),
        ):
            with open(os.path.join(step, name), "w") as f:
                f.write(text)
        tel = os.path.join(t, "tel")
        env = dict(
            os.environ, GS_SAMPLER_PM=pm, GS_SAMPLER_NIC=nic, GS_SAMPLER_JOBCG=cg
        )
        subprocess.run(
            ["timeout", "1.3", "bash", SAMPLER, os.path.join(tel, "nodes"), "0.2"],
            env=env,
        )
        host = socket.gethostname().split(".")[0]
        self.assertEqual(os.listdir(os.path.join(tel, "nodes")).count(host + ".csv"), 1)
        with open(os.path.join(tel, "nodes", "cgroup", host + ".steps.csv")) as f:
            rows = list(csv.DictReader(f))
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual(rows[0]["mem_current"], "4096")
        self.assertEqual(rows[0]["ntasks"], "1")
        with open(os.path.join(tel, "nodes", host + ".csv")) as f:
            header = f.readline().strip().split(",")
        self.assertIn("nic_hni_pause_sent", header)
        self.assertIn("nic_hni_llr_rx_replay_event", header)
        out = os.path.join(t, "summary.json")
        self.assertEqual(st.main(["x", tel, out]), 0)
        with open(out) as f:
            summary = json.load(f)
        self.assertEqual(summary["totals"]["nodes_sampled"], 1)
        self.assertEqual(
            summary["cgroup_steps"]["0"]["task_memory_peak_max_bytes"], 9999
        )


class SamplerWait(unittest.TestCase):
    """The sampler's wait, and the helper that ends one with a lost timer."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.out = os.path.join(self.tmp, "nodes")
        # A name of its own for sleep, to find the helper's afterwards.
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.sleeps = os.path.join(self.tmp, "sleeps")
        path = os.path.join(self.bin, "sleep")
        with open(path, "w") as f:
            f.write(
                '#!/bin/bash\necho $$ >> %s\nexec %s "$@"\n'
                % (shlex.quote(self.sleeps), shlex.quote(shutil.which("sleep")))
            )
        os.chmod(path, 0o755)

    def start(self, interval, wake, **extra):
        env = dict(
            os.environ,
            PATH=self.bin + os.pathsep + os.environ["PATH"],
            GS_SAMPLER_PM=os.path.join(self.tmp, "pm"),
            GS_SAMPLER_NIC=os.path.join(self.tmp, "nic"),
            GS_SAMPLER_JOBCG=os.path.join(self.tmp, "cg"),
            GS_SAMPLER_WAKE=str(wake),
            **extra,
        )
        p = subprocess.Popen(
            ["bash", SAMPLER, self.out, str(interval)],
            env=env,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def times(self):
        host = socket.gethostname().split(".")[0]
        path = os.path.join(self.out, host + ".csv")
        with open(path) as f:
            lines = f.read().split("\n")[1:-1]  # whole lines only
        return [float(line.split(",")[0]) for line in lines]

    def helper_sleeps(self):
        """PIDs of the helper's sleeps that still run."""
        with open(self.sleeps) as f:
            return [int(p) for p in f if self.runs(int(p))]

    @staticmethod
    def runs(pid):
        try:
            with open("/proc/%d/stat" % pid) as f:
                return f.read().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False

    @unittest.skipUnless(late_read.GCC, "needs gcc")
    def test_goes_on_after_a_lost_read_timer(self):
        lib = late_read.build(self.tmp)
        self.start(0.2, 0.5, LD_PRELOAD=lib)
        time.sleep(4)
        self.assertGreater(len(self.times()), 3)

    def test_a_wake_only_adds_a_sample(self):
        # The wait stays `interval` long when the helper does not end it, and
        # its line ends one wait, not the ones after it. The interval is much
        # longer than a busy machine delays a tick.
        self.start(2, 3)
        time.sleep(8)
        times = self.times()
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertEqual(times, sorted(times))
        short = [g for g in gaps if g < 1.8]
        self.assertGreaterEqual(len(short), 1, gaps)
        self.assertLessEqual(len(short), 2, gaps)
        # After the first wake (3 s) the timed waits go on: no gap is as
        # long as the time between two wakes.
        self.assertGreaterEqual(len(times), 5, gaps)
        self.assertLess(max(gaps), 2.7, gaps)

    def test_helper_ends_with_the_sampler(self):
        p = self.start(0.2, 30)
        time.sleep(1.5)
        self.assertEqual(len(self.helper_sleeps()), 1)
        p.terminate()
        self.assertEqual(p.wait(timeout=10), 0)
        time.sleep(0.5)
        self.assertEqual(self.helper_sleeps(), [])

    def test_helper_ends_after_the_sampler_was_killed(self):
        p = self.start(0.2, 1)
        time.sleep(1.5)
        p.kill()
        p.wait()
        time.sleep(2.5)
        self.assertEqual(self.helper_sleeps(), [])
        with open(self.sleeps) as f:
            count = len(f.readlines())
        time.sleep(1.5)
        with open(self.sleeps) as f:
            self.assertEqual(len(f.readlines()), count)


class SamplesEndEarly(unittest.TestCase):
    HEAD = "time_s,pm_power,pm_energy,pm_cpu_energy,pm_memory_energy\n"

    def summarize(self, ends, phases="", tail=""):
        """The summary of nodes n1, n2, ... sampled from 0 s to ends[i] s."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        os.makedirs(os.path.join(tmp, "nodes"))
        for i, end in enumerate(ends, 1):
            with open(os.path.join(tmp, "nodes", "n%d.csv" % i), "w") as f:
                f.write(self.HEAD)
                for t in range(end + 1):
                    f.write("%d,300,%d,%d,%d\n" % (1000 + t, 300 * t, t, t))
                if i == 1:
                    f.write(tail)
        with open(os.path.join(tmp, "job.txt"), "w") as f:
            f.write("   NodeList=n[1-%d]\n" % len(ends))
        with open(os.path.join(tmp, "phases.txt"), "w") as f:
            f.write(phases)
        out = os.path.join(tmp, "out.json")
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(st.main(["", tmp, out]), 0)
        with open(out) as f:
            return json.load(f), printed.getvalue()

    def test_a_node_that_stops_before_run_end_is_named(self):
        phases = "PHASE run_start 1002\nPHASE run_end 1018\n"
        s, text = self.summarize([20, 9, 20], phases)
        self.assertEqual(s["nodes_ended_early"], {"n2": 9.0})
        self.assertEqual(s["totals"]["nodes_ended_early"], 1)
        self.assertIn("WARNING", text)
        self.assertIn("n2: 9.0 s", text)

    def test_all_nodes_that_reach_run_end_are_fine(self):
        phases = "PHASE run_start 1002\nPHASE run_end 1018\n"
        s, text = self.summarize([20, 18, 30], phases)
        self.assertEqual(s["nodes_ended_early"], {})
        self.assertNotIn("WARNING", text)

    def test_a_killed_job_compares_with_the_median_node(self):
        s, _ = self.summarize([60, 57, 20, 61])
        self.assertEqual(s["nodes_ended_early"], {"n3": 38.5})

    def test_a_gap_in_the_middle_is_recorded(self):
        # A lost timer costs up to a minute of samples in the middle of a
        # run; the last sample alone would not show it.
        s, text = self.summarize([20, 20], tail="1065.5,300,13000,65,65\n")
        gaps = {n["node"]: n["sample_gap_max_s"] for n in s["nodes"]}
        self.assertEqual(gaps, {"n1": 45.5, "n2": 1.0})
        self.assertEqual(s["totals"]["sample_gap_max_s"], 45.5)
        self.assertIn("longest gap between samples 45.5 s", text)

    def test_a_cut_last_line_is_dropped(self):
        # 32 nodes of the November 2026 sweep: the sampler was killed while
        # writing, "179" was read as the time and interval_s was negative.
        for tail in ("10", "1021.5,300,6"):
            with self.subTest(tail=tail):
                s, _ = self.summarize([20, 20], tail=tail)
                n1 = next(n for n in s["nodes"] if n["node"] == "n1")
                self.assertEqual((n1["interval_s"], n1["energy_j"]), (20, 6000))
                self.assertEqual(s["totals"]["energy_j"], 12000)


class Phases(unittest.TestCase):
    def rows(self, t_end=10.0, energy_per_s=10.0):
        return [
            {"time_s": str(t), "pm_energy": str(t * energy_per_s)}
            for t in (0.0, 2.0, 4.0, 6.0, 8.0, t_end)
        ]

    def test_interpolated_between_samples(self):
        phases = {"idle_start": 1.0, "idle_end": 3.0, "run_start": 3.0, "run_end": 9.0}
        out = st.phase_energy({"a": self.rows(), "b": self.rows()}, phases, True)
        self.assertEqual(out["idle"]["energy_j"], 40.0)  # 2 nodes x 2 s x 10 W
        self.assertEqual(out["idle"]["node_power_mean_w"], 10.0)
        self.assertEqual(out["run"]["energy_j"], 120.0)

    def test_a_marker_outside_a_nodes_samples_gives_none(self):
        phases = {"run_start": 3.0, "run_end": 12.0}
        out = st.phase_energy({"a": self.rows(), "b": self.rows()}, phases, True)
        self.assertIsNone(out["run"]["energy_j"])

    def test_not_all_nodes_sampled_gives_none(self):
        phases = {"run_start": 3.0, "run_end": 9.0}
        out = st.phase_energy({"a": self.rows()}, phases, False)
        self.assertIsNone(out["run"]["energy_j"])

    def test_phases_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("PHASE job_start 100\nnoise\nPHASE run_start 101.5\nPHASE x\n")
        try:
            self.assertEqual(
                st.read_phases(f.name), {"job_start": 100.0, "run_start": 101.5}
            )
        finally:
            os.remove(f.name)


class CgroupSteps(unittest.TestCase):
    def test_peaks_and_cpu(self):
        tmp = tempfile.mkdtemp()
        try:
            d = os.path.join(tmp, "nodes", "cgroup")
            head = [
                "time_s",
                "step",
                "mem_current",
                "anon",
                "file",
                "shmem",
                "cpu_usage_usec",
                "ntasks",
            ]
            write_csv(
                os.path.join(d, "n1.steps.csv"),
                head,
                [
                    [1, "0", 100, 60, 30, 10, 1000000, 2],
                    [2, "0", 300, 200, 90, 10, 3000000, 2],
                    [2, "1", 50, 50, 0, 0, 0, 1],
                ],
            )
            write_csv(
                os.path.join(d, "n2.steps.csv"),
                head,
                [
                    [1, "0", 200, 0, 0, 0, 0, 2],
                    [2, "0", 150, 0, 0, 0, 500000, 2],
                ],
            )
            write_csv(
                os.path.join(d, "n1.taskpeak.csv"),
                ["time_s", "step", "task", "memory_peak"],
                [[1, "0", "0", 120], [1, "0", "1", 180]],
            )
            out = st.cgroup_steps(
                tmp,
                [
                    {"step": "9.0", "node_list": "n[1-2]"},
                    {"step": "9.1", "node_list": "n1"},
                ],
            )
            self.assertEqual(out["0"]["nodes_sampled"], 2)
            self.assertEqual(out["0"]["mem_peak_node_max_bytes"], 300)
            self.assertEqual(out["0"]["mem_peak_node_max_anon_bytes"], 200)
            self.assertEqual(out["0"]["mem_peak_nodes_sum_bytes"], 500)
            self.assertEqual(out["0"]["cpu_s_sampled"], 2.5)
            self.assertEqual(out["0"]["task_memory_peak_max_bytes"], 180)
            self.assertIsNone(out["1"]["cpu_s_sampled"])  # one sample: no difference
        finally:
            shutil.rmtree(tmp)

    def test_het_step_split_by_component_nodes(self):
        tmp = tempfile.mkdtemp()
        try:
            d = os.path.join(tmp, "nodes", "cgroup")
            head = [
                "time_s",
                "step",
                "mem_current",
                "anon",
                "file",
                "shmem",
                "cpu_usage_usec",
                "ntasks",
            ]
            for node, mem in (("n1", 100), ("n2", 900)):
                write_csv(
                    os.path.join(d, node + ".steps.csv"),
                    head,
                    [[1, "3", mem, 0, 0, 0, 0, 1], [2, "3", mem, 0, 0, 0, 1000000, 1]],
                )
                write_csv(
                    os.path.join(d, node + ".taskpeak.csv"),
                    ["time_s", "step", "task", "memory_peak"],
                    [[1, "3", "0", mem]],
                )
            steps = [
                {"step": "77.3+0", "node_list": "n1"},
                {"step": "77.3+1", "node_list": "n2"},
            ]
            out = st.cgroup_steps(tmp, steps)
            self.assertEqual(sorted(out), ["3+0", "3+1"])
            self.assertEqual(out["3+0"]["mem_peak_nodes_sum_bytes"], 100)
            self.assertEqual(out["3+1"]["task_memory_peak_max_bytes"], 900)
        finally:
            shutil.rmtree(tmp)


# One rank's perf stat -x, file as perf printed it on Shaheen (8 Dec 2026).
PERF_FILE = """# started on Tue Dec  8 06:58:37 2026

277135634097,,cycles:u,161630939740,100.00,1.715,GHz
1071947701046,,instructions:u,161630939740,100.00,3.87,insn per cycle
57686442,,ls_any_fills_from_sys.dram_io_all:u,161630939740,100.00,356.902,K/sec
9303412052,,fp_ret_sse_avx_ops.all:u,161630939740,80.00,57.560,M/sec
69021473,,l2_cache_req_stat.ic_dc_miss_in_l2:u,161630939740,100.00,427.031,K/sec
161630.94,msec,task-clock:u,161630939740,100.00,0.153,CPUs utilized
0,,context-switches:u,161630939740,100.00,0.000,/sec
"""


class Counters(unittest.TestCase):
    def test_tars_per_node_summed_per_program(self):
        import tarfile

        tmp = tempfile.mkdtemp()
        try:
            for node in ("n1", "n2"):
                src = os.path.join(tmp, node)
                os.makedirs(src)
                for name in (
                    "gray-scott.%s.3.0.csv" % node,
                    "analysis-reader.%s.3.0.csv" % node,
                ):
                    with open(os.path.join(src, name), "w") as f:
                        f.write(PERF_FILE)
                with open(os.path.join(src, "gray-scott.%s.3.1.csv" % node), "w") as f:
                    f.write("# started\n<not counted>,,cycles:u,0,0.00,,\n")
                with tarfile.open(os.path.join(tmp, node + ".tar"), "w") as tar:
                    tar.add(src, arcname=".")
            out = sc.summarize(tmp)
            gs = out["programs"]["gray-scott"]
            self.assertEqual(gs["ranks"], 2)
            self.assertEqual(out["programs"]["gray-scott"]["files_unreadable"], 2)
            self.assertEqual(gs["ipc"], 3.868)
            self.assertEqual(gs["ghz"], 1.715)
            self.assertEqual(gs["cpu_s"], 323.262)
            self.assertEqual(gs["dram_fill_bytes"], 2 * 57686442 * 64)
            self.assertEqual(gs["counted_fraction_min"], 0.8)
            self.assertEqual(out["programs"]["analysis-reader"]["ranks"], 2)
        finally:
            shutil.rmtree(tmp)


class DarshanByProgram(unittest.TestCase):
    # darshan-parser 3.4.7's record lines: module, rank, record id, counter,
    # value, file, mount point, file system (tab-separated).
    def log(self, nprocs):
        rec = "{0}\t{1}\t77\t{2}\t{3}\t/f\t/scratch\tlustre\n"
        return [
            "# exe: /x/install/bin/gray-scott --settings-file=s.json\n",
            "# nprocs: %d\n" % nprocs,
            rec.format("POSIX", 0, "POSIX_BYTES_WRITTEN", 100),
            rec.format("POSIX", 4095, "POSIX_BYTES_WRITTEN", 50),
            rec.format("POSIX", 4096, "POSIX_BYTES_WRITTEN", 7),
            rec.format("POSIX", 4096, "POSIX_F_WRITE_TIME", 0.5),
            rec.format("STDIO", -1, "STDIO_BYTES_READ", 9),
            rec.format("POSIX", 0, "POSIX_MAX_BYTE_READ", 1000),  # not summed
            rec.format("POSIX", 0, "POSIX_BYTES_READ", -1),  # not recorded
        ]

    def test_mpmd_log_split_by_rank(self):
        out = dbp.split(self.log(4128), 4096)
        p = out["programs"]
        self.assertEqual(out["nprocs"], 4128)
        self.assertEqual(p["simulation"], {"posix_bytes_written": 150.0})
        self.assertEqual(
            p["reader"], {"posix_bytes_written": 7.0, "posix_f_write_time": 0.5}
        )
        self.assertEqual(p["shared"], {"stdio_bytes_read": 9.0})

    def test_one_program_log_is_whole(self):
        out = dbp.split(self.log(4096), 4096)
        self.assertEqual(sorted(out["programs"]), ["gray-scott"])
        self.assertEqual(out["programs"]["gray-scott"]["posix_bytes_written"], 157.0)


class CountersRepeatNotPooled(unittest.TestCase):
    def test_counters_repeat_left_out_of_the_repeat_summary(self):
        rows = [
            {"id": "c_r01", "repeat_of": "c"},
            {"id": "c_r02", "repeat_of": "c"},
            {"id": "c_r03", "repeat_of": "c", "counters": True},
        ]
        out = corpus_index.summarize_repeats(rows)
        self.assertEqual([(o["config"], o["runs"]) for o in out], [("c", 2)])

    def test_runs_launched_differently_are_summarised_apart(self):
        # From two results directories, read by the keys the generator writes.
        rows = []
        for settings in (
            {},
            {"fixed_addresses": True},
            {"catalyst_stage": {"enabled": True}},
        ):
            tmp = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
            os.makedirs(os.path.join(tmp, "c_r01"))
            with open(os.path.join(tmp, "c_r01", "settings.json"), "w") as f:
                json.dump(settings, f)
            rows.append(corpus_index.index_run(tmp, "c_r01"))
        out = corpus_index.summarize_repeats(rows)
        self.assertEqual(
            [
                (o["config"], o["fixed_addresses"], o["catalyst_staged"], o["runs"])
                for o in out
            ],
            [("c", False, False, 1), ("c", False, True, 1), ("c", True, False, 1)],
        )


class LengthsNotPooled(unittest.TestCase):
    def test_runs_of_another_length_or_gap_are_summarised_apart(self):
        rows = [
            {"id": f"c_r{i:02d}", "repeat_of": "c", "steps": steps, "plotgap": gap}
            for i in (1, 2, 3)
            for steps, gap in ((65041, 20), (65501, 20), (65501, 100))
        ]
        rows.append({"id": "c_r04", "repeat_of": "c"})  # no settings found
        out = corpus_index.summarize_repeats(rows)
        self.assertEqual(
            [(o["steps"], o["plotgap"], o["runs"]) for o in out],
            [(None, None, 1), (65041, 20, 3), (65501, 20, 3), (65501, 100, 3)],
        )


# ---- CodeRabbit on #262 (each failed before its fix)


class ReviewFixes262(unittest.TestCase):
    def test_a_reset_inside_a_phase_gives_no_energy(self):
        rows = [
            {"time_s": str(t), "pm_energy": str(v)}
            for t, v in ((0, 100), (1, 200), (2, 0), (3, 150), (4, 250))
        ]
        out = st.phase_energy({"a": rows}, {"run_start": 0.0, "run_end": 3.0}, True)
        self.assertIsNone(out["run"]["energy_j"])
        out = st.phase_energy({"a": rows}, {"run_start": 2.0, "run_end": 4.0}, True)
        self.assertEqual(out["run"]["energy_j"], 250.0)

    def test_step_sums_only_when_every_node_has_samples(self):
        tmp = tempfile.mkdtemp()
        try:
            d = os.path.join(tmp, "nodes", "cgroup")
            head = [
                "time_s",
                "step",
                "mem_current",
                "anon",
                "file",
                "shmem",
                "cpu_usage_usec",
                "ntasks",
            ]
            write_csv(
                os.path.join(d, "n1.steps.csv"),
                head,
                [[1, "3", 100, 0, 0, 0, 0, 1], [2, "3", 100, 0, 0, 0, 10, 1]],
            )
            out = st.cgroup_steps(tmp, [{"step": "77.3", "node_list": "n[1-2]"}])
            self.assertEqual(out["3"]["nodes_expected"], 2)
            self.assertEqual(out["3"]["nodes_sampled"], 1)
            self.assertIsNone(out["3"]["mem_peak_nodes_sum_bytes"])
            self.assertIsNone(out["3"]["cpu_s_sampled"])
            self.assertEqual(out["3"]["mem_peak_node_max_bytes"], 100)
        finally:
            shutil.rmtree(tmp)

    def test_mpi_io_records_are_counted(self):
        rec = "{0}\t{1}\t77\t{2}\t{3}\t/f\t/scratch\tlustre\n"
        lines = [
            "# nprocs: 8\n",
            rec.format("MPI-IO", 0, "MPIIO_BYTES_WRITTEN", 64),
            rec.format("MPI-IO", 5, "MPIIO_COLL_WRITES", 3),
            rec.format("MPI-IO", 5, "MPIIO_INDEP_OPENS", 1),
        ]
        p = dbp.split(lines, 4)["programs"]
        self.assertEqual(p["simulation"], {"mpiio_bytes_written": 64.0})
        self.assertEqual(
            p["reader"], {"mpiio_coll_writes": 3.0, "mpiio_indep_opens": 1.0}
        )

    def test_counters_missing_ranks_and_matched_ipc(self):
        import tarfile

        tmp = tempfile.mkdtemp()
        try:
            src = os.path.join(tmp, "n1")
            os.makedirs(src)
            full = "100,,cycles:u,1,100.00,,\n200,,instructions:u,1,100.00,,\n"
            no_ins = (
                "100,,cycles:u,1,100.00,,\n<not counted>,,instructions:u,1,0.00,,\n"
            )
            for name, text in (
                ("gray-scott.n1.3.0.csv", full),
                ("gray-scott.n1.3.1.csv", no_ins),
            ):
                with open(os.path.join(src, name), "w") as f:
                    f.write(text)
            with tarfile.open(os.path.join(tmp, "n1.tar"), "w") as tar:
                tar.add(src, arcname=".")
            out = sc.summarize(tmp, {"gray-scott": 4, "analysis-reader": 2})
            gs = out["programs"]["gray-scott"]
            self.assertEqual(gs["ipc"], 2.0)  # the one rank with both events
            self.assertEqual(gs["ipc_ranks"], 1)
            self.assertEqual(gs["ranks_missing"], 2)
            self.assertEqual(out["programs"]["analysis-reader"]["ranks_missing"], 2)
        finally:
            shutil.rmtree(tmp)


class ReviewFixes262b(unittest.TestCase):
    """Second round on #262 (each failed before its fix)."""

    def test_unreadable_file_is_not_a_missing_rank(self):
        import tarfile

        tmp = tempfile.mkdtemp()
        try:
            src = os.path.join(tmp, "n1")
            os.makedirs(src)
            with open(os.path.join(src, "gray-scott.n1.3.0.csv"), "w") as f:
                f.write("100,,cycles:u,1,100.00,,\n200,,instructions:u,1,100.00,,\n")
            with open(os.path.join(src, "gray-scott.n1.3.1.csv"), "w") as f:
                f.write("# started\n<not counted>,,cycles:u,0,0.00,,\n")
            with tarfile.open(os.path.join(tmp, "n1.tar"), "w") as tar:
                tar.add(src, arcname=".")
            gs = sc.summarize(tmp, {"gray-scott": 4})["programs"]["gray-scott"]
            self.assertEqual(gs["ranks"], 1)
            self.assertEqual(gs["files_unreadable"], 1)
            self.assertEqual(gs["ranks_missing"], 2)  # 4 launched, 2 files
        finally:
            shutil.rmtree(tmp)

    def test_no_files_at_all_still_writes_the_missing_counts(self):
        tmp = tempfile.mkdtemp()
        try:
            out = os.path.join(tmp, "c.json")
            gone = os.path.join(tmp, "counters")  # never created
            self.assertEqual(sc.main(["x", gone, out, "--expect", "gray-scott=8"]), 0)
            with open(out) as f:
                gs = json.load(f)["programs"]["gray-scott"]
            self.assertEqual((gs["ranks"], gs["ranks_missing"]), (0, 8))
        finally:
            shutil.rmtree(tmp)

    def cgroup_dir(self):
        tmp = tempfile.mkdtemp()
        d = os.path.join(tmp, "nodes", "cgroup")
        head = [
            "time_s",
            "step",
            "mem_current",
            "anon",
            "file",
            "shmem",
            "cpu_usage_usec",
            "ntasks",
        ]
        write_csv(
            os.path.join(d, "n1.steps.csv"),
            head,
            [[1, "3", 100, 0, 0, 0, 0, 1], [2, "3", 100, 0, 0, 0, 10, 1]],
        )
        return tmp

    def test_step_sums_need_a_known_node_list(self):
        for steps in (
            None,
            [],
            [{"step": "77.3", "node_list": ""}],
            [{"step": "77.3", "node_list": None}],
        ):
            tmp = self.cgroup_dir()
            try:
                out = st.cgroup_steps(tmp, steps)["3"]
                with self.subTest(steps=steps):
                    self.assertIsNone(out["mem_peak_nodes_sum_bytes"])
                    self.assertIsNone(out["cpu_s_sampled"])
                    self.assertEqual(out["mem_peak_node_max_bytes"], 100)
            finally:
                shutil.rmtree(tmp)


class ReviewFixes262c(unittest.TestCase):
    """Third round on #262 (failed before its fix)."""

    def test_unreadable_task_peak_does_not_reuse_the_previous_one(self):
        # A task whose memory.peak cannot be read (the task exited between
        # the check and the read) must give no row, not the previous task's.
        tmp = tempfile.mkdtemp()
        try:
            cg = os.path.join(tmp, "cg")
            t0 = os.path.join(cg, "step_0", "user", "task_0")
            t1 = os.path.join(cg, "step_0", "user", "task_1")
            os.makedirs(t0)
            os.makedirs(os.path.join(t1, "memory.peak"))  # readable dir, read fails
            for name, text in (
                ("memory.current", "1\n"),
                ("memory.stat", "anon 1\n"),
                ("cpu.stat", "usage_usec 1\n"),
            ):
                with open(os.path.join(cg, "step_0", name), "w") as f:
                    f.write(text)
            with open(os.path.join(t0, "memory.peak"), "w") as f:
                f.write("9999\n")
            env = dict(
                os.environ,
                GS_SAMPLER_PM=os.path.join(tmp, "pm"),
                GS_SAMPLER_NIC=os.path.join(tmp, "nic"),
                GS_SAMPLER_JOBCG=cg,
            )
            out = os.path.join(tmp, "nodes")
            subprocess.run(
                ["timeout", "0.6", "bash", SAMPLER, out, "0.2"],
                env=env,
                stderr=subprocess.DEVNULL,
            )
            host = socket.gethostname().split(".")[0]
            with open(os.path.join(out, "cgroup", host + ".taskpeak.csv")) as f:
                rows = list(csv.DictReader(f))
            self.assertTrue(rows)
            self.assertEqual({r["task"] for r in rows}, {"0"})
        finally:
            shutil.rmtree(tmp)


class ReviewFixes262d(unittest.TestCase):
    """Fourth round on #262 (failed before its fix)."""

    def test_task_special_is_not_a_task(self):
        # Slurm's user/task_special cgroup holds the step's non-task
        # processes; it must not count as a rank or give a task peak.
        tmp = tempfile.mkdtemp()
        try:
            cg = os.path.join(tmp, "cg")
            user = os.path.join(cg, "step_0", "user")
            for name, text in (
                ("memory.current", "1\n"),
                ("memory.stat", "anon 1\n"),
                ("cpu.stat", "usage_usec 1\n"),
            ):
                os.makedirs(os.path.join(cg, "step_0"), exist_ok=True)
                with open(os.path.join(cg, "step_0", name), "w") as f:
                    f.write(text)
            for task, peak in (("task_0", "100\n"), ("task_special", "9999\n")):
                os.makedirs(os.path.join(user, task))
                with open(os.path.join(user, task, "memory.peak"), "w") as f:
                    f.write(peak)
            env = dict(
                os.environ,
                GS_SAMPLER_PM=os.path.join(tmp, "pm"),
                GS_SAMPLER_NIC=os.path.join(tmp, "nic"),
                GS_SAMPLER_JOBCG=cg,
            )
            out = os.path.join(tmp, "nodes")
            subprocess.run(
                ["timeout", "0.6", "bash", SAMPLER, out, "0.2"],
                env=env,
                stderr=subprocess.DEVNULL,
            )
            host = socket.gethostname().split(".")[0]
            with open(os.path.join(out, "cgroup", host + ".taskpeak.csv")) as f:
                rows = list(csv.DictReader(f))
            self.assertTrue(rows)
            self.assertEqual({r["task"] for r in rows}, {"0"})
            with open(os.path.join(out, "cgroup", host + ".steps.csv")) as f:
                steps = list(csv.DictReader(f))
            self.assertTrue(steps)
            self.assertEqual({r["ntasks"] for r in steps}, {"1"})
        finally:
            shutil.rmtree(tmp)

    def test_summary_ignores_task_special_rows(self):
        # Exports written before the sampler fix carry task_special rows;
        # the summary must not take its peak as a task's.
        tmp = tempfile.mkdtemp()
        try:
            d = os.path.join(tmp, "nodes", "cgroup")
            os.makedirs(d)
            with open(os.path.join(d, "n1.steps.csv"), "w") as f:
                f.write(
                    "time_s,step,mem_current,anon,file,shmem,cpu_usage_usec,ntasks\n"
                )
                f.write("1,0,50,1,1,1,1,1\n")
            with open(os.path.join(d, "n1.taskpeak.csv"), "w") as f:
                f.write("time_s,step,task,memory_peak\n")
                f.write("1,0,0,100\n1,0,special,9999\n")
            out = st.cgroup_steps(tmp, None)
            self.assertEqual(out["0"]["task_memory_peak_max_bytes"], 100)
        finally:
            shutil.rmtree(tmp)


class ReviewFixes262e(unittest.TestCase):
    """Fifth round on #262 (failed before its fix)."""

    def test_three_digit_repeat_suffix_is_a_repeat(self):
        # --repeats 99 --counters makes _r100; a run without the settings
        # keys falls back to the suffix, which must read three digits too.
        tmp = tempfile.mkdtemp()
        try:
            run_id = "paper2_strong_N0256_adios_data_r100"
            os.makedirs(os.path.join(tmp, run_id))
            row = corpus_index.index_run(tmp, run_id)
            self.assertEqual(row["repeat_of"], "paper2_strong_N0256_adios_data")
            self.assertEqual(row["repeat"], 100)
        finally:
            shutil.rmtree(tmp)

    def _wrap(self, tmp, job, env_extra=None):
        # A fake perf that records its -o path and LC_NUMERIC, then runs
        # the program.
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir, exist_ok=True)
        log = os.path.join(tmp, "perf.log")
        with open(os.path.join(bindir, "perf"), "w") as f:
            f.write(
                "#!/bin/bash\n"
                f'echo "LC_NUMERIC=$LC_NUMERIC LC_ALL=$LC_ALL $*" >> {log}\n'
                'while [ "$1" != -- ]; do shift; done; shift; exec "$@"\n'
            )
        os.chmod(os.path.join(bindir, "perf"), 0o755)
        env = dict(
            os.environ,
            PATH=bindir + os.pathsep + os.environ["PATH"],
            SLURM_JOB_ID=job,
            LC_NUMERIC="de_DE.UTF-8",
            **(env_extra or {}),
        )
        r = subprocess.run(
            ["bash", WRAP, "true"], env=env, capture_output=True, text=True
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return open(log).read() if os.path.exists(log) else ""

    def test_perf_numbers_use_the_c_locale(self):
        # perf stat -x, prints numbers in LC_NUMERIC: a comma decimal splits
        # the value column.
        tmp = tempfile.mkdtemp()
        job = f"t262e{os.getpid()}a"
        try:
            log = self._wrap(tmp, job)
            self.assertTrue(log.startswith("LC_NUMERIC=C LC_ALL= "), log)
        finally:
            shutil.rmtree(tmp)
            shutil.rmtree(f"/tmp/gs-counters-{job}", ignore_errors=True)

    def test_perf_numbers_use_the_c_locale_under_lc_all(self):
        tmp = tempfile.mkdtemp()
        job = f"t262e{os.getpid()}d"
        try:
            log = self._wrap(tmp, job, {"LC_ALL": "de_DE.UTF-8"})
            self.assertTrue(log.startswith("LC_NUMERIC=C LC_ALL= "), log)
        finally:
            shutil.rmtree(tmp)
            shutil.rmtree(f"/tmp/gs-counters-{job}", ignore_errors=True)

    def test_counters_dir_must_be_ours_and_not_a_link(self):
        # A /tmp/gs-counters-<job> made in advance as a symlink must not be
        # written through; the program still runs, without counters.
        tmp = tempfile.mkdtemp()
        job = f"t262e{os.getpid()}b"
        link = f"/tmp/gs-counters-{job}"
        try:
            target = os.path.join(tmp, "elsewhere")
            os.makedirs(target)
            os.symlink(target, link)
            log = self._wrap(tmp, job)
            self.assertEqual(log, "")
            self.assertEqual(os.listdir(target), [])
        finally:
            shutil.rmtree(tmp)
            if os.path.islink(link):
                os.unlink(link)

    def test_counters_dir_is_private(self):
        tmp = tempfile.mkdtemp()
        job = f"t262e{os.getpid()}c"
        d = f"/tmp/gs-counters-{job}"
        try:
            self._wrap(tmp, job)
            self.assertEqual(os.stat(d).st_mode & 0o777, 0o700)
        finally:
            shutil.rmtree(tmp)
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
