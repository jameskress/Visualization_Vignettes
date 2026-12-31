#!/usr/bin/env python3
"""The backend timing scripts against small inputs with answers worked out by
hand. The formats are the ones Ascent (AscentRuntime::Cleanup, flow's
Workspace::execute) and Kombyne-lite 1.5 write.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(SCRIPTS, name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InTempDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vv-timings-")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)

    def write(self, name, text):
        with open(name, "w") as f:
            f.write(text)


KOMBYNE = """#KOMBYNE 1.5 Timer File
#===============================================================
TimerId, Level, Start, End, Time, Name
     0,      0, 0.0, 10.0, 10.0, KOMBYNE
     1,      1, 0.0, 6.0, 6.0,   execute
     2,      2, 0.0, 4.0, 4.0,     render, slice
     3,      2, 4.0, 5.0, 1.0,     write_png
     4,      1, 6.0, 8.0, 2.0,   execute
     5,      2, 6.0, 7.0, 1.0,     write_png
"""


class AscentTimings(InTempDir):
    def parse(self):
        cmd = [sys.executable, os.path.join(SCRIPTS, "ascent_parse_timings.py")]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode:
            return r, None
        with open("ascent_timings_summary.json") as f:
            return r, json.load(f)

    def test_the_first_column_is_the_step(self):
        """save runs only in step 1; it was reported in step 0, and as 0 s in
        step 1. Ranks 2 and 10 check the numeric order."""
        for rank, t in (("10", 7.0), ("2", 5.0)):
            self.write(
                f"ascent_filter_times_{rank}.csv",
                "0 contour 1.0\n0 [total] 1.5\n"
                f"1 contour 2.0\n1 save {t}\n1 [total] 9.0\n",
            )
        r, data = self.parse()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(data["contour"], {"0": [1.0, 1.0], "1": [2.0, 2.0]})
        self.assertEqual(data["save"], {"0": [None, None], "1": [5.0, 7.0]})
        self.assertEqual(data["[total]"], {"0": [1.5, 1.5], "1": [9.0, 9.0]})

    def test_a_rank_that_stopped_early_is_missing_not_zero(self):
        self.write(
            "ascent_filter_times_0.csv", "0 a 1\n0 [total] 1\n1 a 1\n1 [total] 1\n"
        )
        self.write("ascent_filter_times_1.csv", "0 a 3\n0 [total] 3\n")
        data = self.parse()[1]
        self.assertEqual(data["[total]"], {"0": [1.0, 3.0], "1": [1.0, None]})

    def test_two_runs_in_one_file_are_refused(self):
        """Ascent appends to the file of an earlier run in the same place."""
        run = "0 a 1\n0 [total] 1\n1 a 1\n1 [total] 1\n"
        self.write("ascent_filter_times_0.csv", run + run)
        r, _ = self.parse()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("more than one run", r.stderr)

    def test_a_first_run_of_one_step_is_not_added_to_the_second(self):
        run = "0 a 1\n0 [total] 1\n"
        self.write("ascent_filter_times_0.csv", run + run + "1 a 1\n1 [total] 1\n")
        r, _ = self.parse()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("more than one run", r.stderr)

    def test_kombyne_s_files_in_the_same_place_are_left_out(self):
        """Both write one file per rank; Kombyne's stopped the strict reader."""
        self.write("timings.0000.txt", KOMBYNE)
        r, _ = self.parse()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("No Ascent timing files", r.stderr)
        self.write("ascent_filter_times_0.csv", "0 a 1\n0 [total] 1\n")
        self.write("ascent_filter_times_1.csv", "0 a 3\n0 [total] 3\n")
        r, data = self.parse()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(data, {"a": {"0": [1.0, 3.0]}, "[total]": {"0": [1.0, 3.0]}})
        self.assertIn("Left out 1 Kombyne", r.stdout)
        self.write("ascent_filter_times_1.csv", "0 a 3\n0 [to")
        self.assertNotEqual(self.parse()[0].returncode, 0)

    def test_an_empty_file_is_not_a_rank_without_times(self):
        """Such as Kombyne's of a killed run, which has no header to know it by."""
        self.write("ascent_filter_times_0.csv", "0 a 1\n0 [total] 1\n")
        self.write("timings.0001.txt", "")
        r, _ = self.parse()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("timings.0001.txt", r.stderr)

    def test_a_plot_without_totals_is_an_error(self):
        self.write("s.json", '{"a": {"0": [1.0]}}')
        script = os.path.join(SCRIPTS, "ascent_timings_plotter.py")
        r = subprocess.run(
            [sys.executable, script, "s.json"], capture_output=True, text=True
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("[total]", r.stderr)
        self.assertEqual(os.listdir("."), ["s.json"])

    def test_a_cut_line_or_no_files_is_an_error(self):
        self.assertNotEqual(self.parse()[0].returncode, 0)
        self.write("ascent_filter_times_0.csv", "0 a 1\n0 [to")
        r, _ = self.parse()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ascent_filter_times_0.csv:2", r.stderr)

    def test_the_plot_leaves_missing_times_out(self):
        plotter = load("ascent_timings_plotter")
        out = plotter.process_data_timestep_major(
            {
                "a": {"0": [1.0, 3.0], "1": [1.0, None]},
                "[total]": {"0": [1.0, 3.0], "1": [1.0, None]},
            }
        )
        self.assertEqual(out["flat_total_line_data"], [2.0, 2.0, 1.0, 1.0])
        self.assertEqual(out["flat_stacked_data"]["a"], [1.0, 3.0, 1.0, 0.0])
        self.assertEqual(sorted(out["box_plot_data"]["a"]), [1.0, 1.0, 3.0])


class KombyneTimings(InTempDir):
    def nodes(self):
        data = load("kombyne_timings_plotter").parse_and_process_kombyne_files()
        return {
            i: (p, v) for i, p, v in zip(data["ids"], data["parents"], data["values"])
        }

    def test_nested_timers_are_counted_once(self):
        """Every timer's time holds its children's; the total was their sum
        over all levels, 24 s here for a 10 s run."""
        self.write("timings.0000.txt", KOMBYNE)
        self.write("timings.0001.txt", KOMBYNE)
        nodes = self.nodes()
        self.assertEqual(nodes["KOMBYNE"], ("", 20.0))
        self.assertEqual(nodes["KOMBYNE/execute"], ("KOMBYNE", 16.0))
        self.assertEqual(nodes["KOMBYNE/execute/write_png"], ("KOMBYNE/execute", 4.0))
        self.assertEqual(
            nodes["KOMBYNE/execute/render, slice"], ("KOMBYNE/execute", 8.0)
        )
        self.assertEqual(len(nodes), 4)

    def test_a_plot_that_cannot_be_saved_is_an_error(self):
        class Figure:
            def __getattr__(self, name):
                return lambda *args, **kwargs: None

            def write_image(self, *args, **kwargs):
                raise ValueError("no kaleido")

        express = types.ModuleType("plotly.express")
        express.sunburst = lambda *args, **kwargs: Figure()
        plotly = types.ModuleType("plotly")
        plotly.express = express
        modules = {"plotly": plotly, "plotly.express": express}
        plotter = load("kombyne_timings_plotter")
        with unittest.mock.patch.dict(sys.modules, modules):
            with self.assertRaisesRegex(SystemExit, "kaleido"):
                plotter.plot_sunburst_to_pdf({})

    def test_ascent_s_files_in_the_same_place_are_left_out(self):
        self.write("timings.0.txt", "0 a 1.0\n0 [total] 1.0\n")
        with self.assertRaisesRegex(SystemExit, "No Kombyne"):
            self.nodes()
        self.write("timings.0000.txt", KOMBYNE)
        self.assertEqual(self.nodes()["KOMBYNE"], ("", 10.0))

    def test_a_cut_file_is_an_error(self):
        """A run that was killed can leave half a line."""
        self.write("timings.0000.txt", KOMBYNE)
        self.write("timings.0001.txt", KOMBYNE[:-20])
        with self.assertRaisesRegex(SystemExit, "timings.0001.txt"):
            self.nodes()


if __name__ == "__main__":
    unittest.main()
