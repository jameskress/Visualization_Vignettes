#!/usr/bin/env python3
"""--outputs, --data-outputs and --transit-gaps of generate_experiments.py.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_run_outputs.py
"""
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SHAHEEN = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(SHAHEEN, "..", "..", "..", ".."))
GENERATOR = os.path.join(SHAHEEN, "2026-WOIV-scripts", "generate_experiments.py")
RENDER = "paper2_transit_small_N0064_ascent_render_r01"
GAP = "paper2_transit_small_g100_N0064_ascent_render_r01"
BASELINE = "paper2_weak_N0064_baseline_r01"
DATA = "paper2_weak_N0064_catalyst_data_r01"


class RunOutputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vv-gen-outputs-")
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        for program in ("gray-scott", "analysis-reader"):
            path = os.path.join(self.bin, program)
            with open(path, "w") as f:
                f.write("#!/bin/bash\nexit 0\n")
            os.chmod(path, 0o755)

    def generate(self, *flags, only=None):
        if only:
            path = os.path.join(self.tmp, "only.txt")
            with open(path, "w") as f:
                f.write("\n".join(only) + "\n")
            flags += ("--only-runs", path)
        command = [sys.executable, GENERATOR, "--repo-path", REPO]
        command += ["--bin-path", self.bin, "--repeats", "3", *flags]
        for name in ("results", "output"):
            command += [f"--{name}-dir", os.path.join(self.tmp, name)]
        return subprocess.run(command, capture_output=True, text=True, timeout=300)

    def settings(self, run):
        with open(os.path.join(self.tmp, "results", run, "settings.json")) as f:
            return json.load(f)

    def sizes(self, *flags):
        r = self.generate("--sizes-only", *flags)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.tmp, "output", "run_sizes.tsv")) as f:
            return {row["id"]: row for row in csv.DictReader(f, delimiter="\t")}

    def test_the_final_rerun_s_lengths(self):
        r = self.generate(
            *("--outputs", "26", "--data-outputs", "3", "--transit-gaps", "100"),
            only=(RENDER, GAP, BASELINE, DATA),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        for run, steps, gap in ((RENDER, 501, 20), (GAP, 2501, 100), (DATA, 41, 20)):
            s = self.settings(run)
            self.assertEqual((s["steps"] - 65000, s["plotgap"]), (steps, gap), run)
        self.assertEqual(self.settings(BASELINE)["steps"], 65501)
        self.assertEqual(self.settings(GAP)["repeat_of"], GAP[:-4])

    def test_sizes_and_the_runs_that_the_gap_adds(self):
        usual = self.sizes()
        rows = self.sizes("--outputs", "26", "--transit-gaps", "100")
        added = set(rows) - set(usual)
        self.assertEqual(set(usual) - set(rows), set())
        self.assertIn(GAP, added)
        # Two backends, three repeats, the four 16:1 sizes.
        self.assertEqual(len(added), 2 * 3 * 4, added)
        for run in added:
            self.assertRegex(run, r"_g100_N\d+_(ascent|catalyst)_render_r0\d$")
        for run, row in rows.items():
            if run.startswith("paper1_") or "_data_" in run and run in usual:
                self.assertEqual(row, usual[run])
        for run in (RENDER, GAP):
            self.assertEqual(rows[run]["output_steps"], "26")

    def test_longer_runs_need_room_for_their_step_logs(self):
        """About 510 bytes per rank and step were measured (41 steps, 512
        nodes); past 256 MB per node the program writes one file per rank."""
        rows = self.sizes("--outputs", "26", "--transit-gaps", "100", "500")
        size = {gap: rows[GAP.replace("g100", f"g{gap}")] for gap in (100, 500)}
        logs = 64 * 64 * 510  # bytes per step of 64 nodes, 64 ranks each
        self.assertGreater(int(size[100]["bytes"]), 2501 * logs)
        self.assertLess(int(size[100]["bytes"]), 2501 * logs * 1.3)
        self.assertLess(int(size[100]["files"]), 1000)
        self.assertGreater(int(size[500]["files"]), 64 * 64)

    def test_another_length_never_joins_earlier_runs(self):
        r = self.generate(only=[RENDER])
        self.assertEqual(r.returncode, 0, r.stderr)
        for run in (RENDER, RENDER.replace("_r01", "_r02")):
            r = self.generate("--outputs", "26", only=[run])
            self.assertNotEqual(r.returncode, 0, run)
            self.assertIn("steps", r.stderr)
        self.assertEqual(self.settings(RENDER)["steps"], 65041)

    def test_no_line_per_rank_and_step_on_stderr(self):
        """At INFO every rank prints a line each step; srun could not drain
        them at 512 nodes, and a 2501-step run stalled (30 Dec 2026)."""
        paper1 = "paper1_func_N0064_inline_ascent_render"
        level = {RENDER: "WARNING", BASELINE: "WARNING", paper1: "INFO"}
        r = self.generate(only=level)
        self.assertEqual(r.returncode, 0, r.stderr)
        for run, expected in level.items():
            with open(os.path.join(self.tmp, "output", run + ".sbat")) as f:
                found = re.findall(r"--logging-level=(\w+)", f.read())
            self.assertEqual(found, [expected], run)

    def test_values_that_make_no_sense_are_refused(self):
        for flags in (
            ("--outputs", "0"),
            ("--data-outputs", "-1"),
            ("--transit-gaps", "20"),
            ("--transit-gaps", "0"),
            ("--transit-gaps", "300"),
            ("--transit-gaps", "100", "100"),
        ):
            r = self.generate(*flags)
            self.assertEqual(r.returncode, 2, flags)
            self.assertIn(flags[0], r.stderr)


if __name__ == "__main__":
    unittest.main()
