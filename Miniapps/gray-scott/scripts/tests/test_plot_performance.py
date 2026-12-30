#!/usr/bin/env python3
"""plot_performance.py against small summaries with answers worked out by hand.

Needs pandas, numpy and matplotlib.
"""
import csv
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "../../sites/shaheen/2026-WOIV-scripts/plot_performance.py")
COLS = "total_step compute_step write_step init_writer writer_open rss_MB".split()
STATS = "mean min max p25 p75".split()


class PlotPerformance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vv-plot-")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def summary(self, run, total, compute, write=0.0, init=0.0, opened=0.0, steps=2):
        """Equal steps from 65000 on; the set-up is in the first one's record."""
        values = [t / steps for t in (total, compute, write)] + [init, opened, 10.0]
        with open(os.path.join(self.dir, f"summary_{run}.csv"), "w") as f:
            w = csv.writer(f)
            w.writerow(["step"] + [f"{c}_{s}" for c in COLS for s in STATS])
            for i in range(steps):
                w.writerow([65000 + i] + [v for v in values for _ in STATS])
                values[3:5] = [0.0, 0.0]

    def run_script(self, *options):
        return subprocess.run(
            [sys.executable, SCRIPT, *options],
            cwd=self.dir,
            env=dict(os.environ, MPLBACKEND="Agg"),
            capture_output=True,
            text=True,
            timeout=120,
        )

    def bars(self):
        r = self.run_script("--numbers", "n.json")
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in ("fig_heartbeat_plot.png", "fig_overhead_stacked_bar.png"):
            self.assertTrue(os.path.exists(os.path.join(self.dir, name)))
        with open(os.path.join(self.dir, "n.json")) as f:
            return json.load(f)

    def test_the_set_up_is_added_to_the_loop(self):
        """Loop 20 s: 10 compute, 5 write, 5 other, of which the baseline has
        2. Set-up 4 + 1 s before the loop, so the bar is 25 s."""
        self.summary("baseline", 12.0, 10.0, opened=0.5)
        self.summary("catalyst_render", 20.0, 10.0, 5.0, 4.0, 1.0)
        bars = self.bars()
        self.assertEqual(
            bars["Catalyst (Render)"],
            {
                "compute": 10.0,
                "baseline_other": 2.0,
                "extra_other": 3.0,
                "unsplit_other": 0.0,
                "init_writer": 4.0,
                "writer_open": 1.0,
                "write": 5.0,
            },
        )
        self.assertEqual(sum(bars["Baseline"].values()), 12.5)

    def test_without_a_baseline_no_run_stands_in_for_it(self):
        self.summary("adios_data", 20.0, 10.0, 5.0)
        self.summary("ascent_data", 30.0, 10.0, 5.0)
        bars = self.bars()
        for name, other in (("ADIOS (Data)", 5.0), ("Ascent (Data)", 15.0)):
            self.assertEqual(bars[name]["unsplit_other"], other)
            self.assertEqual(bars[name]["extra_other"], 0.0)

    def test_no_summaries_is_an_error(self):
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual(os.listdir(self.dir), [])

    def test_runs_of_different_length_are_pointed_out(self):
        self.summary("baseline", 12.0, 10.0)
        self.summary("ascent_data", 30.0, 10.0, steps=3)
        r = self.run_script()
        self.assertIn("Ascent (Data): 3", r.stderr)

    def test_a_log_without_the_writer_s_creation_is_pointed_out(self):
        """A log that holds only 0 there did not record it."""
        self.summary("catalyst_render", 20.0, 10.0, 5.0, 0.0, 1.0)
        self.summary("ascent_render", 20.0, 10.0, 5.0, 2.0, 1.0)
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("not recorded: Catalyst (Render)\n", r.stderr)

    def test_the_figure_has_the_mark_and_the_legend_hides_no_bar(self):
        self.summary("baseline", 20.0, 10.0, 5.0, 0.0, 1.0)
        self.summary("ascent_render", 20.0, 10.0, 5.0, 2.0, 1.0)
        code = (
            "import sys, plot_performance as p\n"
            "sys.argv = ['x']; p.main(); fig = p.plt.gcf(); ax = fig.axes[0]\n"
            "print([t.get_text() for t in ax.texts], [t.get_text() for t in fig.texts])\n"
            "fig.canvas.draw(); box = ax.get_legend().get_window_extent()\n"
            "print('hidden', any(box.overlaps(a.get_window_extent())"
            " for a in list(ax.patches) + list(ax.texts)))\n"
        )
        env = dict(os.environ, MPLBACKEND="Agg", PYTHONPATH=os.path.dirname(SCRIPT))
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run(
            [sys.executable, "-c", code],
            cwd=self.dir,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("['21.0s\u2020', '23.0s'] ['\u2020 The time", r.stdout)
        self.assertIn("hidden False", r.stdout)

    def test_a_run_of_another_size_is_not_split_by_the_baseline(self):
        self.summary("baseline", 12.0, 10.0, init=0.1)
        self.summary("kombyne_data", 20.0, 10.0, 5.0, 1.0)
        bar = self.bars()["Kombyne (Data)"]
        self.assertEqual(
            (bar["baseline_other"], bar["extra_other"], bar["unsplit_other"]),
            (0.0, 0.0, 5.0),
        )

    def test_the_figures_show_the_numbers(self):
        self.summary("baseline", 12.0, 10.0, init=0.5)
        self.summary("catalyst_render", 20.0, 10.0, 5.0, 4.0, 1.0)
        code = (
            "import plot_performance as p\n"
            "d = p.load(); d['Catalyst (Render)']['total_step_p75'] = 50.0\n"
            "p.plot_heartbeat(d); print(p.plt.gcf().axes[0].get_ylim()[1])\n"
            "p.plot_breakdown(p.breakdown(d)); bars = p.plt.gcf().axes[0].patches\n"
            "print(sum(b.get_height() for b in bars[1::2]))\n"
            "print(max(b.get_y() + b.get_height() for b in bars))\n"
        )
        env = dict(os.environ, MPLBACKEND="Agg", PYTHONPATH=os.path.dirname(SCRIPT))
        r = subprocess.run(
            [sys.executable, "-c", code],
            cwd=self.dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([float(v) for v in r.stdout.split()[-3:]], [60.0, 25.0, 25.0])

    def test_the_quartiles_fit_in_the_heartbeat(self):
        """A few very fast ranks can put the 75th percentile well above the
        mean; the axis ended at 1.2 times the mean."""
        spec = importlib.util.spec_from_file_location("plot_performance", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertGreater(module.axis_top([1.0, 1.0], [1.0, 2.0]), 2.0)
        self.assertAlmostEqual(module.axis_top([1.0, 2.0], [1.0, 2.0]), 2.4)


if __name__ == "__main__":
    unittest.main()
