#!/usr/bin/env python3
"""large-runs/reduce.sh and scalability_plotting.py against hand-made runs.

Needs pandas, numpy and matplotlib.
"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
LARGE = os.path.join(HERE, "..", "..", "sites", "shaheen", "large-runs")
COLS = "total_step compute_step write_step init_writer writer_open rss_MB".split()
STATS = "mean min max p25 p75".split()


class InTempDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vv-scaling-")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def run_script(self, *cmd):
        env = dict(os.environ, MPLBACKEND="Agg")
        env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + env["PATH"]
        return subprocess.run(
            cmd, cwd=self.dir, env=env, capture_output=True, text=True, timeout=120
        )


class Plotting(InTempDir):
    def summary(self, run, total, compute=10.0, write=0.0, init=0.0, opened=0.0):
        """Two steps: all set-up and half of the rest in the first."""
        values = [total / 2, compute / 2, write / 2, init, opened, 10.0]
        with open(os.path.join(self.dir, f"summary_{run}.csv"), "w") as f:
            w = csv.writer(f)
            w.writerow(["step"] + [f"{c}_{s}" for c in COLS for s in STATS])
            w.writerow([65000] + [v for v in values for _ in STATS])
            values[3:5] = [0.0, 0.0]
            w.writerow([65001] + [v for v in values for _ in STATS])

    def plot(self):
        script = os.path.join(LARGE, "scalability_plotting.py")
        r = self.run_script(sys.executable, script, "--numbers", "numbers.json")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.dir, "numbers.json")) as f:
            return json.load(f)

    def figures(self):
        return sorted(f for f in os.listdir(self.dir) if f.endswith(".png"))

    def test_the_parts_of_a_bar_add_up_to_the_run(self):
        """Loop 20 s, of which 10 compute and 5 write; set-up 4 + 1 s before
        the loop. The baseline's own 'other' is 2 s, so 3 s are extra."""
        self.summary("strong_N0256_baseline", 12.0)
        self.summary("strong_N0256_catalyst_render", 20.0, 10.0, 5.0, 4.0, 1.0)
        bar = self.plot()["breakdown"]["catalyst_render N=256"]
        self.assertEqual(
            bar,
            {
                "compute": 10.0,
                "baseline_other": 2.0,
                "extra_other": 3.0,
                "unsplit_other": 0.0,
                "write": 5.0,
                "setup": 5.0,
            },
        )

    def test_a_baseline_slower_than_the_run_does_not_lengthen_the_bar(self):
        self.summary("strong_N0256_baseline", 18.0)
        self.summary("strong_N0256_ascent_render", 20.0, 10.0, 5.0)
        bar = self.plot()["breakdown"]["ascent_render N=256"]
        self.assertEqual(sum(bar.values()), 20.0)
        self.assertEqual((bar["baseline_other"], bar["extra_other"]), (5.0, 0.0))

    def test_the_baseline_s_other_time_is_of_one_repeat(self):
        for i, (total, compute) in enumerate(((20, 19), (21, 10), (30, 11)), 1):
            self.summary(f"strong_N0256_baseline_r{i:02d}", total, compute)
        self.summary("strong_N0256_ascent_render", 40.0, 10.0)
        bar = self.plot()["breakdown"]["ascent_render N=256"]
        self.assertEqual((bar["baseline_other"], bar["extra_other"]), (11.0, 19.0))

    def test_one_point_of_the_staging_sweep_is_drawn(self):
        self.summary("transit_sweep_64_N4096_S064_ascent_render", 20.0)
        self.assertEqual(self.plot()["sweep"], {"ascent_render": {"64": 20.0}})

    def test_without_a_baseline_nothing_is_called_extra(self):
        self.summary("strong_N0256_ascent_render", 20.0, 10.0, 5.0)
        bar = self.plot()["breakdown"]["ascent_render N=256"]
        self.assertEqual((bar["extra_other"], bar["unsplit_other"]), (0.0, 5.0))

    def test_ratios_use_the_smallest_size_or_are_left_out(self):
        for n, base, asc in ((8, 10.0, None), (64, 20.0, 20.0), (512, 20.0, 25.0)):
            self.summary(f"weak_N{n:04d}_baseline", base)
            if asc:
                self.summary(f"weak_N{n:04d}_ascent_render", asc)
        numbers = self.plot()["weak"]
        self.assertEqual(
            numbers["baseline"]["ratio"], {"8": 1.0, "64": 0.5, "512": 0.5}
        )
        self.assertEqual(numbers["ascent_render"]["seconds"], {"64": 20.0, "512": 25.0})
        self.assertIsNone(numbers["ascent_render"]["ratio"])

    def test_every_size_and_the_median_repeat(self):
        for n, times in ((256, (40.0, 90.0, 42.0)), (3072, (10.5, 10.0, 30.0))):
            for i, t in enumerate(times, 1):
                self.summary(f"strong_N{n:04d}_adios_data_r{i:02d}", t)
        numbers = self.plot()["strong"]["adios_data"]
        self.assertEqual(numbers["seconds"], {"256": 42.0, "3072": 10.5})
        self.assertEqual(numbers["ratio"], {"256": 1.0, "3072": 4.0})

    def test_of_two_repeats_the_breakdown_shows_the_faster_and_says_so(self):
        """The scaling plot has their median, 30 s; the parts of a bar are of
        one repeat, 20 s."""
        self.summary("strong_N0256_adios_data_r01", 40.0, 30.0, 5.0)
        self.summary("strong_N0256_adios_data_r02", 20.0, 10.0, 5.0)
        numbers = self.plot()
        self.assertEqual(numbers["strong"]["adios_data"]["seconds"], {"256": 30.0})
        self.assertEqual(sum(numbers["breakdown"]["adios_data N=256"].values()), 20.0)
        code = (
            "import scalability_plotting as s\n"
            "s.save = lambda fig, name: print(\n"
            "    *(ax.get_title() for ax in fig.axes), fig.get_suptitle())\n"
            "s.draw_breakdown(s.breakdown())\n"
            "s.draw_heartbeat()\n"
        )
        with unittest.mock.patch.dict(os.environ, PYTHONPATH=LARGE):
            r = self.run_script(sys.executable, "-c", code)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("faster of the middle two"), 2, r.stdout)

    def test_in_transit_beside_the_inline_run_of_the_same_size(self):
        self.summary("weak_N0064_ascent_render", 20.0)
        self.summary("transit_small_N0064_ascent_render", 12.0)
        numbers = self.plot()
        self.assertEqual(
            numbers["transit"]["small N=64"],
            {"inline ascent_render": 20.0, "in transit ascent_render": 12.0},
        )
        self.assertIn("paper2_transit_comparison.png", self.figures())

    def test_runs_of_different_length_are_not_compared(self):
        for n in ("0256", "1024", "4096"):
            self.summary(f"strong_N{n}_baseline", 12.0)
        with open(os.path.join(self.dir, "summary_strong_N1024_baseline.csv")) as f:
            lines = f.readlines()
        with open(
            os.path.join(self.dir, "summary_strong_N1024_baseline.csv"), "w"
        ) as f:
            f.writelines(lines[:-1])
        script = os.path.join(LARGE, "scalability_plotting.py")
        r = self.run_script(sys.executable, script)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("summary_strong_N1024_baseline.csv", r.stderr)
        self.assertEqual(self.figures(), [])

    def test_runs_that_have_no_figure_are_named(self):
        self.summary("strong_N0256_baseline", 12.0)
        self.summary("strong_N0256_catalyst_volume_r01", 20.0)
        r = self.run_script(
            sys.executable, os.path.join(LARGE, "scalability_plotting.py")
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Not plotted: catalyst_volume", r.stdout)

    def test_close_times_still_have_axis_labels(self):
        """Between two powers of two the axis had no label at all."""
        self.summary("strong_N3072_adios_data", 20.5)
        self.summary("strong_N3328_adios_data", 19.7)
        code = (
            "import scalability_plotting as s\n"
            "figures = []\n"
            "s.save = lambda fig, name: figures.append(fig)\n"
            "s.draw_scaling('strong', s.scaling('strong'), 'Speedup', 'x')\n"
            "for fig in figures:\n"
            "    ax = fig.axes[0]; lo, hi = ax.get_ylim()\n"
            "    print(sum(lo <= t <= hi for t in ax.get_yticks()))\n"
        )
        with unittest.mock.patch.dict(os.environ, PYTHONPATH=LARGE):
            r = self.run_script(sys.executable, "-c", code)
        self.assertEqual(r.returncode, 0, r.stderr)
        counts = [int(count) for count in r.stdout.split()]
        self.assertEqual(len(counts), 2, "one for the times, one for the ratio")
        self.assertGreaterEqual(min(counts), 2)

    def test_powers_of_two_keep_their_exact_labels(self):
        for n, t in ((256, 4300.0), (512, 2100.0), (1024, 1000.0)):
            self.summary(f"strong_N{n:04d}_adios_data", t)
        code = (
            "import scalability_plotting as s\n"
            "figures = []\n"
            "s.save = lambda fig, name: figures.append(fig)\n"
            "s.draw_scaling('strong', s.scaling('strong'), 'Speedup', 'x')\n"
            "figures[0].canvas.draw()\n"
            "ticks = figures[0].axes[0].get_yticklabels()\n"
            "print(*(t.get_text() for t in ticks))\n"
        )
        with unittest.mock.patch.dict(os.environ, PYTHONPATH=LARGE):
            r = self.run_script(sys.executable, "-c", code)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLessEqual({"1024", "2048", "4096"}, set(r.stdout.split()))

    def test_no_summaries_is_an_error_and_draws_nothing(self):
        r = self.run_script(
            sys.executable, os.path.join(LARGE, "scalability_plotting.py")
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.figures(), [])


class Reduce(InTempDir):
    def attempt(self, run, name, total, when):
        d = os.path.join(self.dir, run, "perf", name)
        os.makedirs(os.path.join(d, "steps"))
        rec = {"step": 1, "rss_MB": 1.0, "t": {"total_step": total}}
        with open(os.path.join(d, "steps", "node_0.jsonl"), "w") as f:
            f.write(json.dumps(rec) + "\n")
        with open(os.path.join(d, "metadata.json"), "w") as f:
            json.dump({"mpi": {"ranks": 1}}, f)
        os.utime(d, (when, when))

    def reduce(self):
        return self.run_script("bash", os.path.join(LARGE, "reduce.sh"))

    def total(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return float(next(csv.DictReader(f))["total_step_mean"])

    def test_every_run_there_is_with_its_newest_attempt(self):
        self.attempt("paper2_strong_N2048_adios_data_r02", "a", 1.0, 1000)
        self.attempt("paper2_strong_N2048_adios_data_r02", "b", 2.0, 2000)
        self.attempt("paper2_transit_hero3072_N3072_ascent_render", "a", 3.0, 1000)
        r = self.reduce()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.total("summary_strong_N2048_adios_data_r02.csv"), 2.0)
        self.assertEqual(
            self.total("summary_transit_hero3072_N3072_ascent_render.csv"), 3.0
        )

    def test_the_run_with_counters_is_not_a_timed_repeat(self):
        """--counters adds _r04 under perf and Darshan's tracing."""
        for run, counters in (("r03", False), ("r04", True)):
            run = "paper2_strong_N0256_baseline_" + run
            self.attempt(run, "a", 1.0, 1000)
            settings = {"counters": True} if counters else {}
            with open(os.path.join(self.dir, run, "settings.json"), "w") as f:
                json.dump(settings, f, indent=4)
        old = os.path.join(self.dir, "summary_strong_N0256_baseline_r04.csv")
        open(old, "w").close()
        r = self.reduce()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.total("summary_strong_N0256_baseline_r03.csv"), 1.0)
        self.assertFalse(os.path.exists(old))

    def test_settings_that_cannot_be_read_are_not_a_timed_repeat(self):
        run = "paper2_strong_N0256_baseline_r04"
        self.attempt(run, "a", 1.0, 1000)
        for text in ('{"L": 64, "count', "", "[]"):
            with self.subTest(text):
                with open(os.path.join(self.dir, run, "settings.json"), "w") as f:
                    f.write(text)
                r = self.reduce()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(run + "/settings.json", r.stdout)
                left = [f for f in os.listdir(self.dir) if f.startswith("summary_")]
                self.assertEqual(left, [])

    def test_a_failed_reduction_leaves_no_old_summary(self):
        self.attempt("paper2_weak_N0008_baseline", "a", 1.0, 1000)
        self.assertEqual(self.reduce().returncode, 0)
        steps = os.path.join(self.dir, "paper2_weak_N0008_baseline/perf/a/steps")
        with open(os.path.join(steps, "node_0.jsonl"), "a") as f:
            f.write('{"step": 2, "rss')
        self.assertNotEqual(self.reduce().returncode, 0)
        left = [f for f in os.listdir(self.dir) if f.startswith("summary_")]
        self.assertEqual(left, [])

    def test_a_run_without_timers_or_no_run_at_all_fails(self):
        self.assertNotEqual(self.reduce().returncode, 0)
        os.makedirs(os.path.join(self.dir, "paper2_weak_N0008_baseline", "perf"))
        r = self.reduce()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("paper2_weak_N0008_baseline", r.stdout)


if __name__ == "__main__":
    unittest.main()
