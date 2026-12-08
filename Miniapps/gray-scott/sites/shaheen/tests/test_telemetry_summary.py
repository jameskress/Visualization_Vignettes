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
import csv
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "2026-WOIV-scripts")
sys.path.insert(0, SCRIPTS)
import summarize_telemetry as st  # noqa: E402

SAMPLER = os.path.join(SCRIPTS, "node_sampler.sh")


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
            out = st.cgroup_steps(tmp)
            self.assertEqual(out["0"]["nodes"], 2)
            self.assertEqual(out["0"]["mem_peak_node_max_bytes"], 300)
            self.assertEqual(out["0"]["mem_peak_node_max_anon_bytes"], 200)
            self.assertEqual(out["0"]["mem_peak_nodes_sum_bytes"], 500)
            self.assertEqual(out["0"]["cpu_s"], 2.5)
            self.assertEqual(out["0"]["task_memory_peak_max_bytes"], 180)
            self.assertIsNone(out["1"]["cpu_s"])  # one sample: no difference
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
