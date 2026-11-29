#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_machines.py -- machine descriptions, the headline counts and each
# configuration's last-run date on the dashboard
#
#   python3 -m unittest -v Testing/test_machines.py
#
# 28 Nov 2026, James: configurations were named but never described ("we
# don't have a machines description section anywhere"); the headline said
# "last run 24 Nov" as if every site ran that day; and "187 / 189 latest
# results pass" sat beside "no failures" without saying what the other two
# were. Each of those is pinned here.
#
# Standard library only.
#
# Author: James Kress, <james@jameskress.com>

import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dashboard  # noqa: E402
import machines  # noqa: E402

NOW = datetime.datetime(2026, 11, 29, 12, 0, 0)


def rec(passed=None, version="6.2.1"):
    """A record: passed True/False gives gate verdicts (schema 6+), None an
    older record that only says the run finished."""
    out = {
        "machine_info": {"paraview_version": version},
        "execution_time": 1.0,
        "run_succeeded": True,
    }
    if passed is not None:
        out["verdicts"] = {
            "passed": passed,
            "run": True,
            "image": "PASS" if passed else "FAIL",
        }
    return out


def states(spec):
    """{(config, "ParaView"): config_state} from {config: {vignette: (ts, record)}}."""
    return {
        (config, "ParaView"): dashboard.config_state(
            "ParaView", {v: [pair] for v, pair in vignettes.items()}, NOW
        )
        for config, vignettes in spec.items()
    }


class TheCommittedDescriptions(unittest.TestCase):
    def test_every_entry_is_complete(self):
        described = machines.load()
        retired = set(dashboard.load_retired())
        self.assertTrue(described)
        for config, entry in described.items():
            with self.subTest(config=config):
                self.assertEqual(
                    machines.entry_problems(config, entry, config in retired), []
                )

    def test_every_configuration_with_results_is_described(self):
        histories = dashboard.load_histories()
        self.assertEqual(sorted({c for c, _ in histories} - set(machines.load())), [])

    def test_the_site_matches_the_dashboard_grouping(self):
        for config, entry in machines.load().items():
            self.assertEqual(entry["site"], dashboard.site_of(config), config)

    def test_no_host_name_reaches_the_page(self):
        published = dashboard.public_machines()
        self.assertIn("workstation", published)
        self.assertNotIn("KW61316", repr(published))


class HeadlineCounts(unittest.TestCase):
    def test_every_status_is_named_with_its_cells(self):
        st = states(
            {
                "site-a": {
                    "ex01_pvScreenshot": ("2026-11-23T10:00:00", rec(True)),
                    "ex11_pvStateVerification": ("2026-11-14T10:00:00", rec(None)),
                }
            }
        )
        totals = dict.fromkeys(dashboard.STATUS_ORDER, 0)
        for state in st.values():
            for key, count in state["counts"].items():
                totals[key] += count
        parts, detail = dashboard.render_summary(st, totals)
        text = "".join(parts)
        self.assertIn(
            "1</span><span class='muted'> / 2</span> latest results pass", text
        )
        # Zero failures is said as a count, not as "no failures" beside a
        # pass count that leaves results unexplained.
        self.assertIn("0 fail", text)
        self.assertIn("1 ran, no verdict", text)
        self.assertNotIn("no failures", text)
        self.assertIn("site-a ParaView ex11 (2026-11-14)", detail)
        self.assertIn("predates the comparison gates", detail)

    def test_ran_ok_is_not_called_ok(self):
        self.assertEqual(dashboard.STATUS["ran_ok"][1], "ran, no verdict")

    def test_a_failure_lists_where(self):
        st = states(
            {"site-b": {"ex02_pvAnimation": ("2026-11-23T10:00:00", rec(False))}}
        )
        totals = dict.fromkeys(dashboard.STATUS_ORDER, 0)
        totals.update(st[("site-b", "ParaView")]["counts"])
        parts, detail = dashboard.render_summary(st, totals)
        self.assertIn("dot bad", "".join(parts))
        self.assertIn("site-b ParaView ex02", detail)


class LastRunPerConfiguration(unittest.TestCase):
    def setUp(self):
        dashboard.PAGE_NAMES.clear()

    def test_no_single_last_run_date(self):
        st = states(
            {
                "recent": {"ex01_pvScreenshot": ("2026-11-24T10:00:00", rec(True))},
                "older": {"ex01_pvScreenshot": ("2026-09-01T10:00:00", rec(True))},
                "stale": {"ex01_pvScreenshot": ("2026-03-01T10:00:00", rec(True))},
            }
        )
        dashboard.PAGE_NAMES.update(dashboard.page_names({"recent", "older", "stale"}))
        out = dashboard.render_freshness(st, ["recent", "older", "stale"], NOW)
        self.assertIn("recent</span><span class='fd'>24 Nov", out)
        self.assertIn("older</span><span class='fd'>01 Sep", out)
        # The age is in words; the dot only repeats it.
        self.assertIn("89 days ago", out)
        self.assertIn("stale: no run in 273 days", out)
        self.assertEqual(out.count("dot warn"), 1)
        self.assertEqual(out.count("dot bad"), 1)

    def test_retired_configurations_are_left_out(self):
        st = states({"gone": {"ex01_pvScreenshot": ("2026-11-24T10:00:00", rec(True))}})
        st[("gone", "ParaView")]["retired"] = {"since": "2026-11-25"}
        self.assertEqual(dashboard.config_last_runs(st, ["gone"]), {})


class MachinePages(unittest.TestCase):
    ENTRY = {
        "site": "Other",
        "system": "My cluster",
        "partition": "cpu",
        "summary": "A CPU node.",
        "node_selection": "--partition=cpu",
        "cpu": "AMD EPYC 9654",
        "logical_cpus": 192,
        "smt": False,
        "memory_gb": 384,
        "gpu": "none",
        "rendering": "Mesa (software)",
        "os": "Rocky Linux 9.4",
        "scheduler": "Slurm",
        "launcher": "srun",
        "whole_node": "yes",
        "energy": [],
        "tools": ["ParaView"],
        "batch_script": "Testing/x.sbat",
        "notes": "",
    }

    def setUp(self):
        dashboard.PAGE_NAMES.clear()
        dashboard.PAGE_NAMES.update(dashboard.page_names({"mine"}))

    def test_every_required_field_but_the_grouping_is_shown(self):
        out = dashboard.render_machine("mine", self.ENTRY)
        for key, label in dashboard.MACHINE_LABELS:
            if key in machines.REQUIRED_KEYS:
                self.assertIn("<dt>{0}</dt>".format(label), out, key)
        shown = {k for k, _ in dashboard.MACHINE_LABELS}
        self.assertEqual(set(machines.REQUIRED_KEYS) - shown, {"site", "summary"})
        self.assertIn("<dd>off</dd>", out)
        self.assertIn("<dd>384 GB</dd>", out)
        self.assertIn("<dd>none</dd>", out)
        self.assertNotIn("<dt>Notes</dt>", out)

    def test_the_configuration_page_folds_the_details(self):
        out = dashboard.render_machine("mine", self.ENTRY, heading=False, folded=True)
        self.assertIn("<details><summary>Machine details</summary>", out)
        self.assertIn("<p>A CPU node.</p>", out)

    def test_machines_page_groups_by_site_and_marks_retired(self):
        st = states({"mine": {"ex01_pvScreenshot": ("2026-11-24T10:00:00", rec(True))}})
        st[("mine", "ParaView")]["retired"] = {"since": "2026-11-25"}
        out = dashboard.render_machines_page(
            {"mine": self.ENTRY}, ["mine", "undescribed"], st, "now"
        )
        self.assertIn("<h2>Other</h2>", out)
        self.assertIn("Retired. A CPU node.", out)
        self.assertIn("No description yet: undescribed.", out)


if __name__ == "__main__":
    unittest.main()
