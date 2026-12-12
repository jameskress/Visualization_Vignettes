#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_merge_summary.py -- the ex11 call merges into the run's summary report
#
# The VisIt suite scripts and the workstation recorder run ex11 in a second
# test_suite.py call (it needs a virtual display). That call rewrote the
# summary report from scratch, so the run's report described ex11 alone:
# every other vignette read as not run, and its slow_storage list was empty
# although the job log printed SLOW STORAGE (Shaheen jobs 16526447 and
# 16526450, 8 Dec 2026). With --merge-summary the second call keeps the first
# call's entries for the vignettes it did not run.
#
# Author: James Kress, <james@jameskress.com>

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_suite  # noqa: E402


def report(results, **lists):
    base = {
        "baseline_refs": [],
        "test_results": results,
        "any_tests_failed": False,
        "failed_image_comparisons": [],
        "failed_text_comparisons": [],
        "failed_numeric_comparisons": [],
        "failed_csv_comparisons": [],
        "failed_runs": [],
        "significant_performance_changes": [],
        "version_comparisons": [],
        "drift_warnings": [],
        "skipped_tests": [],
        "slow_storage": [],
        "storage_probe_unavailable": [],
    }
    base.update(lists)
    return base


OK = {"run_succeeded": True, "image_comparison_passed": True}
NOT_RUN = {"run_succeeded": False, "error": "not run"}


class Merge(unittest.TestCase):
    def setUp(self):
        self.first = report(
            {"ex00_q": OK, "ex09_m": OK, "ex11_s": NOT_RUN},
            slow_storage=[{"ex09_m": {"storage_probe_write_ms": 900.0}}],
        )
        self.second = report({"ex00_q": NOT_RUN, "ex09_m": NOT_RUN, "ex11_s": OK})

    def test_entries_the_second_call_did_not_run_are_kept(self):
        merged = test_suite.merge_summary(self.first, self.second, {"ex11_s"})
        self.assertEqual(merged["test_results"]["ex00_q"], OK)
        self.assertEqual(merged["test_results"]["ex09_m"], OK)
        self.assertEqual(merged["test_results"]["ex11_s"], OK)

    def test_slow_storage_from_the_first_call_survives(self):
        merged = test_suite.merge_summary(self.first, self.second, {"ex11_s"})
        self.assertEqual(
            merged["slow_storage"], [{"ex09_m": {"storage_probe_write_ms": 900.0}}]
        )

    def test_a_failure_in_the_first_call_still_fails_the_run(self):
        self.first["any_tests_failed"] = True
        self.first["failed_image_comparisons"] = ["ex09_m"]
        merged = test_suite.merge_summary(self.first, self.second, {"ex11_s"})
        self.assertTrue(merged["any_tests_failed"])
        self.assertEqual(merged["failed_image_comparisons"], ["ex09_m"])

    def test_the_second_call_wins_for_what_it_ran(self):
        self.first["slow_storage"].append({"ex11_s": {"storage_probe_write_ms": 1.0}})
        merged = test_suite.merge_summary(self.first, self.second, {"ex11_s"})
        names = [list(e)[0] for e in merged["slow_storage"]]
        self.assertEqual(names, ["ex09_m"])

    def test_a_report_older_than_the_job_is_not_merged(self):
        self.assertFalse(test_suite.report_is_fresh(100.0, started=200.0))
        self.assertTrue(test_suite.report_is_fresh(300.0, started=200.0))
        self.assertTrue(test_suite.report_is_fresh(100.0, started=None))

    def test_the_option_exists(self):
        args = test_suite.build_parser().parse_args(
            ["../", "--test_type", "VisIt", "--merge-summary"]
        )
        self.assertTrue(args.merge_summary)


if __name__ == "__main__":
    unittest.main()
