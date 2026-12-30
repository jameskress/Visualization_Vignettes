"""Tests for speed_index.py: the every-machine, every-version grid."""

import datetime
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import speed_index  # noqa: E402


def rec(seconds, version, rev=1, **extra):
    out = {
        "execution_time": seconds,
        "machine_info": {"paraview_version": version},
        "metrics_schema": 8,
        "_rev": rev,
    }
    out.update(extra)
    return out


def ts(day, n=0):
    return "2026-11-{0:02d}T10:00:{1:02d}".format(day, n)


def build(histories, until=datetime.datetime(2026, 11, 24)):
    return speed_index.build(
        histories,
        "ParaView",
        set(),
        lambda r: True,
        lambda v: tuple(int(p) for p in v.split(".")),
        lambda c: c,
        until,
    )


class OwnDraws(unittest.TestCase):
    def test_another_machine_or_vignette_does_not_change_a_range(self):
        def vignettes(*numbers):
            # Twelve uneven repeats each, so a range depends on the draws.
            return {
                "ex{0:02d}_x".format(n): [
                    (ts(10, i), rec(2 + ((i + 1) * (n + 3) * 37) % 101 / 50.0, "6.2.1"))
                    for i in range(12)
                ]
                for n in numbers
            }

        def of_b(histories):
            cells = build(histories)["measures"]["execution_time"]["cells"]
            return [c for c in cells if c["c"] == "b"][0]

        # "a" ran the same times, so the typical runs are the same without it.
        b = vignettes(1, 2, 3, 4, 5)
        alone = of_b({("b", "ParaView"): b})
        beside = of_b({("a", "ParaView"): b, ("b", "ParaView"): b})
        self.assertEqual(beside, alone)
        more = of_b({("b", "ParaView"): dict(b, **vignettes(0))})
        self.assertEqual({v: more["per"][v] for v in b}, alone["per"])


class TypicalRun(unittest.TestCase):
    def test_reference_is_the_median_of_pair_medians_and_stays_fixed(self):
        """A run after the cut-off does not move the typical run."""
        h = {
            ("a", "ParaView"): {
                "ex01_x": [
                    (ts(10, i), rec(s, "6.2.1")) for i, s in enumerate((2, 2, 2))
                ]
            },
            ("b", "ParaView"): {
                "ex01_x": [
                    (ts(10, i), rec(s, "6.2.1")) for i, s in enumerate((4, 4, 4))
                ]
            },
            ("c", "ParaView"): {
                "ex01_x": [
                    (ts(10, i), rec(s, "6.2.1")) for i, s in enumerate((6, 6, 6))
                ]
                + [(ts(25, i), rec(100, "6.2.1")) for i in range(3)]
            },
        }
        data = build(h)
        m = data["measures"]["execution_time"]
        self.assertEqual(m["refs"]["ex01_x"], 4.0)
        self.assertEqual(m["moving"], [])
        self.assertEqual(data["until"], "23 Nov 2026")

    def test_retiring_a_configuration_does_not_move_the_baseline(self):
        h = {
            (c, "ParaView"): {"ex01_x": [(ts(10), rec(s, "6.2.1"))]}
            for c, s in (("a", 2.0), ("b", 4.0), ("c", 6.0))
        }
        data = speed_index.build(
            h,
            "ParaView",
            {"c"},
            lambda r: True,
            lambda v: tuple(int(p) for p in v.split(".")),
            lambda c: c,
            datetime.datetime(2026, 11, 24),
        )
        m = data["measures"]["execution_time"]
        self.assertEqual(m["refs"]["ex01_x"], 4.0)
        self.assertNotIn("c", data["configs"])

    def test_a_vignette_with_no_record_before_the_cutoff_is_flagged(self):
        h = {("a", "ParaView"): {"ex01_x": [(ts(25), rec(3, "6.2.1"))]}}
        m = build(h)["measures"]["execution_time"]
        self.assertEqual(m["moving"], ["ex01_x"])
        self.assertEqual(m["refs"]["ex01_x"], 3.0)

    def test_only_the_newest_code_counts(self):
        h = {
            ("a", "ParaView"): {
                "ex01_x": [
                    (ts(10), rec(50, "6.2.1", rev=1)),
                    (ts(11), rec(2, "6.2.1", rev=2)),
                ]
            }
        }
        m = build(h)["measures"]["execution_time"]
        self.assertEqual(m["refs"]["ex01_x"], 2.0)


class Cells(unittest.TestCase):
    def history(self, slow_runs):
        """Machine a is the reference; b runs ex01 at slow_runs, ex02 at 2 s."""
        h = {}
        for config, ex01 in (("a", (2.0, 2.0, 2.0)), ("b", slow_runs)):
            h[(config, "ParaView")] = {
                "ex01_x": [(ts(10, i), rec(s, "6.2.1")) for i, s in enumerate(ex01)],
                "ex02_y": [(ts(10, i), rec(2.0, "6.2.1")) for i in range(len(ex01))],
            }
        return h

    def cell(self, data, config, version="6.2.1"):
        cells = data["measures"]["execution_time"]["cells"]
        return next(c for c in cells if c["c"] == config and c["v"] == version)

    def test_index_is_the_geometric_mean_of_ratios(self):
        # References: ex01 median of (2, 8) = 5, ex02 2. b: (8/5 * 2/2) ** 0.5.
        b = self.cell(build(self.history((8.0, 8.0, 8.0))), "b")
        self.assertAlmostEqual(b["i"], (8 / 5) ** 0.5, places=3)

    def test_steady_runs_have_a_tight_range_and_one_run_has_none(self):
        steady = self.cell(build(self.history((8.0, 8.0, 8.0))), "b")
        self.assertAlmostEqual(steady["lo"], steady["hi"], places=3)
        single = self.cell(build(self.history((8.0,))), "b")
        self.assertIsNone(single["lo"])

    def test_a_row_is_averaged_over_its_newest_versions_vignettes(self):
        h = self.history((2.0, 2.0, 2.0))
        # b at an older version ran only ex01: marked, over 1 of 2.
        h[("b", "ParaView")]["ex01_x"].append((ts(5), rec(2.0, "6.1.0")))
        old = self.cell(build(h), "b", "6.1.0")
        self.assertEqual((old["n"], old["of"]), (1, 2))
        # The newest version's vignettes set the row, and its cell has all.
        new = self.cell(build(h), "b", "6.2.1")
        self.assertEqual((new["n"], new["of"]), (2, 2))


class RowsAndScopes(unittest.TestCase):
    def test_a_partial_run_at_a_new_version_does_not_shrink_the_row(self):
        h = {
            ("a", "ParaView"): {
                "ex01_x": [(ts(10), rec(2.0, "6.2.1")), (ts(11), rec(2.0, "6.3.0"))],
                "ex02_y": [(ts(10), rec(3.0, "6.2.1"))],
            }
        }
        cells = build(h)["measures"]["execution_time"]["cells"]
        new = next(c for c in cells if c["v"] == "6.3.0")
        old = next(c for c in cells if c["v"] == "6.2.1")
        self.assertEqual((old["n"], old["of"]), (2, 2))
        self.assertEqual((new["n"], new["of"]), (1, 2))
        self.assertEqual(new["used"], ["ex01_x"])

    def test_cpu_keeps_to_the_latest_scope(self):
        older = rec(2, "6.1.0", cpu_seconds=1.0, cpu_measurement_scope="tree")
        newer = rec(2, "6.2.1", cpu_seconds=9.0, cpu_measurement_scope="slurm")
        h = {("a", "ParaView"): {"ex01_x": [(ts(10), older), (ts(11), newer)]}}
        cells = build(h)["measures"]["cpu_seconds"]["cells"]
        self.assertEqual([c["v"] for c in cells], ["6.2.1"])

    def test_a_later_change_of_method_does_not_move_the_baseline(self):
        """A and B at 2 s and 6 s CPU before the cut-off: typical 4 s. A
        changing scope afterwards must not take its early runs out."""

        def cpu(seconds, scope, day):
            return (
                ts(day),
                rec(2, "6.2.1", cpu_seconds=seconds, cpu_measurement_scope=scope),
            )

        h = {
            ("a", "ParaView"): {
                "ex01_x": [cpu(2.0, "tree", 10), cpu(30.0, "slurm", 25)]
            },
            ("b", "ParaView"): {"ex01_x": [cpu(6.0, "tree", 10)]},
        }
        m = build(h)["measures"]["cpu_seconds"]
        self.assertEqual(m["refs"]["ex01_x"], 4.0)
        self.assertEqual(m["moving"], [])

    def test_staged_cells_say_so(self):
        """CodeRabbit on #267: a staged time is marked in its cell, and a
        machine's staged and unstaged runs are not mixed."""
        h = {
            ("shaheen", "ParaView"): {
                "ex01_x": [
                    (ts(10), rec(30, "6.2.1")),
                    (ts(11), rec(10, "6.2.1", output_staged=True)),
                ]
            },
            ("ws", "ParaView"): {"ex01_x": [(ts(10), rec(12, "6.2.1"))]},
        }
        cells = {c["c"]: c for c in build(h)["measures"]["execution_time"]["cells"]}
        self.assertEqual(cells["shaheen"]["st"], ["ex01_x"])
        self.assertEqual(cells["shaheen"]["per"]["ex01_x"][0], 10)
        self.assertEqual(cells["ws"]["st"], [])
        import html

        section, script = speed_index.render({"tools": ["ParaView"]}, html.escape)
        self.assertIn("<dt>Time</dt>", section)
        self.assertEqual(script.count("+stagedTip(c,"), 2)  # both tooltips
        # Pre-review of #267: it shows on every measure, not only time, and
        # staging has its own definition, which says older unstaged
        # versions of a staged machine are left out.
        self.assertNotIn("in this time", script)
        self.assertIn("<dt>Staged</dt>", section)
        self.assertIn("left out until they are rerun staged", section)

    def test_staging_is_chosen_before_runs_without_the_figure_drop_out(self):
        """CodeRabbit on #267: a staged run with no CPU sample must not let an
        older unstaged CPU time stand for the machine."""
        cpu = dict(cpu_measurement_scope="process_tree")
        h = {
            ("shaheen", "ParaView"): {
                "ex01_x": [
                    (ts(10), rec(30, "6.2.1", cpu_seconds=50.0, **cpu)),
                    (ts(11), rec(10, "6.2.1", output_staged=True)),
                ]
            },
            ("ws", "ParaView"): {
                "ex01_x": [(ts(10), rec(12, "6.2.1", cpu_seconds=20.0, **cpu))]
            },
        }
        cells = {c["c"]: c for c in build(h)["measures"]["cpu_seconds"]["cells"]}
        self.assertNotIn("shaheen", cells)  # no staged CPU time to show
        self.assertIn("ws", cells)

    def test_the_combined_tooltip_counts_only_the_vignettes_used(self):
        import html
        import shutil
        import subprocess

        node = shutil.which("node")
        if (
            not node
            or subprocess.run([node, "-e", "1"], capture_output=True).returncode
        ):
            self.skipTest("no working node to run the page's JavaScript")
        _, script = speed_index.render({"tools": ["ParaView"]}, html.escape)
        start = script.index("function stagedTip(c,v){")
        end = script.index(" function view(", start)
        probe = (
            script[start:end]
            + "var c={st:['ex01_x','ex09_z'],used:['ex01_x']};"
            + "console.log(JSON.stringify([stagedTip(c,null),stagedTip(c,'ex09_z')]));"
        )
        out = subprocess.run(
            [node, "-e", probe], capture_output=True, text=True, timeout=30
        )
        combined, single = json.loads(out.stdout)
        self.assertIn("1 of these vignettes", combined)
        self.assertIn("it wrote", single)  # ex09 keeps its own label

    def test_a_version_outside_the_rows_set_still_shows_per_vignette(self):
        h = {
            ("a", "ParaView"): {
                "ex01_x": [(ts(10), rec(2.0, "6.1.0"))],
                "ex02_y": [(ts(11), rec(3.0, "6.2.1"))],
            }
        }
        cells = build(h)["measures"]["execution_time"]["cells"]
        old = next(c for c in cells if c["v"] == "6.1.0")
        self.assertIsNone(old["i"])
        self.assertIn("ex01_x", old["per"])

    def test_the_page_gets_the_class(self):
        h = {
            ("a", "ParaView"): {
                "ex01_x": [(ts(10, i), rec(2.0, "6.2.1")) for i in range(3)]
            },
            ("b", "ParaView"): {
                "ex01_x": [(ts(10, i), rec(8.0, "6.2.1")) for i in range(3)]
            },
        }
        cells = build(h)["measures"]["execution_time"]["cells"]
        b = next(c for c in cells if c["c"] == "b")
        self.assertEqual(b["k"], "slow2")
        self.assertEqual(b["per"]["ex01_x"][4], "slow2")


class Colour(unittest.TestCase):
    def test_coloured_only_beyond_the_noise(self):
        c = speed_index.colour
        self.assertEqual(c(1.3, 1.2, 1.4), "slow2")
        self.assertEqual(c(1.1, 1.05, 1.15), "slow1")
        self.assertEqual(c(0.9, 0.85, 0.95), "fast1")
        self.assertEqual(c(0.7, 0.6, 0.75), "fast2")
        # The range covers 1x: within the noise.
        self.assertEqual(c(1.3, 0.9, 1.6), "")
        # Beyond the noise but under 5%: not coloured either.
        self.assertEqual(c(1.03, 1.02, 1.04), "")
        # One run per vignette: noise unknown.
        self.assertEqual(c(1.3, None, None), "one")


class Memory(unittest.TestCase):
    def test_only_pss_memory_counts(self):
        h = {
            ("a", "ParaView"): {
                "ex01_x": [
                    (
                        ts(10, 0),
                        rec(
                            2,
                            "6.2.1",
                            memory_usage_mb=500.0,
                            memory_measurement_scope="slurm-steps-plus-local-tree",
                        ),
                    ),
                    (
                        ts(10, 1),
                        rec(
                            2,
                            "6.2.1",
                            memory_usage_mb=400.0,
                            memory_measurement_scope="child-tree-pss",
                        ),
                    ),
                ]
            }
        }
        m = build(h)["measures"]["memory_usage_mb"]
        self.assertEqual(m["refs"]["ex01_x"], 400.0)


class EmptyFrozenSelection(unittest.TestCase):
    """CodeRabbit on #267: an empty frozen selection is an answer; live
    samples must not stand in for it."""

    def test_an_empty_frozen_selection_is_kept(self):
        early = datetime.datetime(2026, 11, 10)
        late = datetime.datetime(2026, 11, 25)
        until = datetime.datetime(2026, 11, 24)
        samples = {("cfg", "ex01", "v"): [(early, 2.0), (late, 30.0)]}
        refs, moving = speed_index.references(samples, until, frozen_samples={})
        self.assertEqual(refs["ex01"], 16.0)
        self.assertIn("ex01", moving)


if __name__ == "__main__":
    unittest.main()
