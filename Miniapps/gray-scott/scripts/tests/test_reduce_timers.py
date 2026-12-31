#!/usr/bin/env python3
"""reduce_timers.py against small logs with answers worked out by hand.

Needs pandas and numpy.
"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REDUCE = os.path.join(
    HERE, *[".."] * 2, "sites", "shaheen", "2026-WOIV-scripts", "reduce_timers.py"
)
HEADER = "step,rss_MB,init_writer,writer_open,compute_step,write_step,total_step\n"


class ReduceTimers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vv-reduce-")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.run_dir = os.path.join(tmp.name, "run")
        os.makedirs(self.run_dir)
        self.out = os.path.join(tmp.name, "out.csv")

    def write(self, name, text):
        with open(os.path.join(self.run_dir, name), "w") as f:
            f.write(text)

    def reduce(self, *options):
        r = subprocess.run(
            [sys.executable, REDUCE, *options, self.run_dir, self.out],
            capture_output=True,
            text=True,
            timeout=120,
        )
        rows = {}
        if os.path.exists(self.out):
            with open(self.out) as f:
                rows = {int(row["step"]): row for row in csv.DictReader(f)}
        return r, rows

    def record(self, step, total, rss=10.0, **timers):
        return json.dumps(
            {"step": step, "rss_MB": rss, "t": dict(timers, total_step=total)}
        )

    def test_a_missing_file_is_seen_from_the_run_s_own_rank_count(self):
        self.write("node_0.jsonl", self.record(7, 1.0) + "\n")
        self.write("metadata.json", '{"mpi": {"ranks": 2}}')
        r, rows = self.reduce("--complete")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("1 of 2 ranks", r.stderr)
        self.assertEqual(rows, {})
        r, rows = self.reduce()
        self.assertEqual((r.returncode, len(rows)), (0, 1), r.stderr)
        self.assertIn("1 of 2 ranks", r.stderr)

    def test_the_rank_count_is_found_from_the_steps_folder_too(self):
        os.makedirs(os.path.join(self.run_dir, "steps"))
        self.write("steps/node_0.jsonl", self.record(7, 1.0) + "\n")
        self.write("metadata.json", '{"mpi": {"ranks": 2}}')
        self.run_dir = os.path.join(self.run_dir, "steps")
        r, _ = self.reduce("--complete")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("1 of 2 ranks", r.stderr)

    def test_a_rank_count_that_cannot_be_read_is_not_a_missing_one(self):
        """A rank without any file shows only in the run's own rank count."""
        self.write("node_0.jsonl", self.record(7, 1.0) + "\n")
        for name, text in (
            ("cut", '{"mpi": {"ranks": 2'),
            ("empty", ""),
            ("no count", '{"mpi": {}}'),
            ("null", '{"mpi": {"ranks": null}}'),
            ("zero", '{"mpi": {"ranks": 0}}'),
            ("a list", "[]"),
            ("infinite", '{"mpi": {"ranks": Infinity}}'),
            ("no file", None),
        ):
            with self.subTest(name):
                if text is None:
                    os.remove(os.path.join(self.run_dir, "metadata.json"))
                else:
                    self.write("metadata.json", text)
                r, rows = self.reduce("--complete")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("metadata.json", r.stderr)
                self.assertEqual(rows, {})
                r, rows = self.reduce()
                self.assertEqual((r.returncode, len(rows)), (0, 1), r.stderr)
                self.assertIn("WARNING", r.stderr)
                self.assertIn("metadata.json", r.stderr)
                os.remove(self.out)

    def test_an_old_run_without_metadata_is_reduced(self):
        """The CSV logs are older than metadata.json."""
        self.write("rank_0.csv", HEADER + "7,10,0,0,1,0,1\n")
        r, rows = self.reduce("--complete")
        self.assertEqual((r.returncode, len(rows)), (0, 1), r.stderr)
        self.assertEqual(r.stderr, "")

    def test_statistics_over_the_ranks_of_each_step(self):
        for node, (a, b) in enumerate(((1.0, 2.0), (3.0, 6.0))):
            self.write(
                f"node_{node}.jsonl",
                "\n".join(self.record(s, t, io=t / 2) for t in (a, b) for s in (7, 8))
                + "\n",
            )
        r, rows = self.reduce()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(rows), [7, 8])
        got = [
            float(rows[7]["total_step_" + m]) for m in "mean min max p25 p75".split()
        ]
        self.assertEqual(got, [3.0, 1.0, 6.0, 1.75, 3.75])
        self.assertEqual(float(rows[7]["io_mean"]), 1.5)

    def test_a_timer_a_rank_did_not_log_is_not_zero(self):
        self.write("node_0.jsonl", self.record(1, 1.0, Vis_Time=4.0) + "\n")
        self.write("node_1.jsonl", self.record(1, 1.0) + "\n")
        self.write("node_2.jsonl", self.record(1, 1.0, Vis_Time=None) + "\n")
        self.assertEqual(float(self.reduce()[1][1]["Vis_Time_mean"]), 4.0)

    def test_a_step_time_that_is_null_stops_it(self):
        """The mean would be over the other ranks only."""
        self.write("metadata.json", '{"mpi": {"ranks": 2}}')
        self.write("node_0.jsonl", self.record(1, 1.0) + "\n")
        for name, bad in (
            ("total_step", self.record(1, None)),
            ("rss_MB", self.record(1, 1.0, rss=None)),
            ("step", self.record(None, 1.0)),
        ):
            with self.subTest(name):
                self.write("node_1.jsonl", bad + "\n")
                r, rows = self.reduce()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("node_1.jsonl:1", r.stderr)
                self.assertEqual(rows, {})

    def test_the_old_csv_logs(self):
        self.write("rank_0.csv", HEADER + "1,10,0,0,1,0,1\n")
        self.write("rank_1.csv", HEADER + "1,30,0,0,3,0,3\n")
        r, rows = self.reduce()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(float(rows[1]["total_step_mean"]), 2.0)
        self.assertEqual(float(rows[1]["rss_MB_max"]), 30.0)

    def test_a_rank_that_cannot_be_read_stops_it(self):
        """A bad old CSV was left out, and the rest reported as the run."""
        good = HEADER + "1,10,0,0,1,0,1\n"
        for name, bad in (
            ("other columns", "step,x\n1,2\n"),
            ("empty", ""),
            ("no steps", HEADER),
            ("cut line", HEADER + "1,10,0,0,3,0,3\n2,10,0"),
        ):
            with self.subTest(name):
                self.write("rank_0.csv", good)
                self.write("rank_1.csv", bad)
                r, rows = self.reduce()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("rank_1.csv", r.stderr)
                self.assertEqual(rows, {})

    def test_ranks_with_fewer_steps_are_named(self):
        """Step 2 is a mean over one rank of two: a warning in the job's own
        reduction (a killed run still gets its summary), an error on request."""
        self.write("node_0.jsonl", self.record(1, 1.0) + "\n" + self.record(2, 1.0))
        self.write("node_1.jsonl", self.record(1, 3.0))
        r, rows = self.reduce("--complete")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(rows, {})
        r, rows = self.reduce()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("step 2 has 1 of 2", r.stderr)
        self.assertEqual(len(rows), 2)

    def test_a_cut_json_line_stops_it(self):
        self.write("node_0.jsonl", self.record(1, 1.0) + '\n{"step": 2, "rss')
        r, rows = self.reduce()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(rows, {})


if __name__ == "__main__":
    unittest.main()
