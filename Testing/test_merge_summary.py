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

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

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

    def test_the_second_calls_not_run_entries_are_dropped(self):
        # A real ex11 call lists every other vignette as "not selected in this
        # run"; merged, those entries contradicted the kept passes (pre-review
        # of #268, 14 Dec 2026).
        why = "not selected in this run (an older result was ignored)"
        self.second["skipped_tests"] = [{"ex00_q": why}, {"ex09_m": why}]
        merged = test_suite.merge_summary(self.first, self.second, {"ex11_s"})
        self.assertEqual(merged["skipped_tests"], [])

    def test_baseline_refs_follow_the_merged_results(self):
        self.first["test_results"]["ex00_q"] = dict(OK, baseline_ref="aaa")
        self.first["baseline_refs"] = ["aaa"]
        self.second["test_results"]["ex11_s"] = dict(OK, baseline_ref="bbb")
        self.second["test_results"]["ex00_q"] = dict(NOT_RUN, baseline_ref="old")
        self.second["baseline_refs"] = ["old", "bbb"]
        merged = test_suite.merge_summary(self.first, self.second, {"ex11_s"})
        self.assertEqual(merged["baseline_refs"], ["aaa", "bbb"])

    def test_a_key_only_the_earlier_report_has_is_kept(self):
        self.first["build_identity"] = {"paraview": "6.2.1"}
        self.first["extra_list"] = [{"ex00_q": 1}]
        merged = test_suite.merge_summary(self.first, self.second, {"ex11_s"})
        self.assertEqual(merged["build_identity"], {"paraview": "6.2.1"})
        self.assertEqual(merged["extra_list"], [{"ex00_q": 1}])

    def test_lists_are_in_vignette_order(self):
        self.first["failed_runs"] = [{"ex09_m": {}}]
        self.second["failed_runs"] = [{"ex11_s": {}}]
        self.first["slow_storage"] = [{"ex09_m": {}}]
        self.second["slow_storage"] = [{"ex11_s": {}}]
        merged = test_suite.merge_summary(self.second, self.first, {"ex00_q", "ex09_m"})
        self.assertEqual(
            [list(e)[0] for e in merged["failed_runs"]], ["ex09_m", "ex11_s"]
        )

    def test_merge_decision(self):
        mine = {"summary_run": "job1"}
        self.assertIsNone(test_suite.merge_decision(mine, "job1", {"ex11_s"}))
        self.assertIn(
            "another run", test_suite.merge_decision(mine, "job2", {"ex11_s"})
        )
        self.assertIn("another run", test_suite.merge_decision({}, "job1", {"ex11_s"}))
        self.assertIn("not set", test_suite.merge_decision(mine, None, {"ex11_s"}))
        self.assertIn("no vignettes", test_suite.merge_decision(mine, "job1", set()))

    def test_the_option_exists(self):
        args = test_suite.build_parser().parse_args(
            ["../", "--test_type", "VisIt", "--merge-summary"]
        )
        self.assertTrue(args.merge_summary)


# Two real create_summary_report calls, the way a suite script makes them: one
# for ex00, then the separate ex11 call with --merge-summary.
MACHINE = "unit-test-merge"
REPORT = os.path.join(HERE, "VisIt_{0}_summary_report.json".format(MACHINE))


def write_result(suite, name):
    testing = os.path.join(suite, name, "Testing")
    os.makedirs(testing, exist_ok=True)
    with open(os.path.join(testing, test_suite.RUN_RESULT_FILENAME), "w") as f:
        json.dump({"succeeded": True}, f)
    return os.path.realpath(testing)


def call(suite, selected, merge, token):
    env = {test_suite.SUMMARY_RUN_ENV: token} if token else {}
    out = io.StringIO()
    with mock.patch.dict(os.environ, env, clear=False):
        if not token:
            os.environ.pop(test_suite.SUMMARY_RUN_ENV, None)
        with mock.patch.object(
            test_suite, "SELECTED_THIS_RUN", set(selected)
        ), mock.patch.object(test_suite, "LOCAL_RUN", True):
            with contextlib.redirect_stdout(out):
                report = test_suite.create_summary_report(
                    suite, "VisIt", MACHINE, False, check_performance=False, merge=merge
                )
    return report, out.getvalue()


class TwoCalls(unittest.TestCase):
    def setUp(self):
        self.suite = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.suite, True)
        self.addCleanup(lambda: os.path.exists(REPORT) and os.remove(REPORT))
        self.ex00 = write_result(self.suite, "ex00_demo")
        self.ex11 = write_result(self.suite, "ex11_slice")

    def read(self):
        with open(REPORT) as f:
            return json.load(f)

    def test_the_ex11_call_merges_into_its_own_run(self):
        call(self.suite, {self.ex00}, False, "job7")
        _, printed = call(self.suite, {self.ex11}, True, "job7")
        report = self.read()
        self.assertIn("merged into the earlier report", printed)
        self.assertNotIn("skipped", report["test_results"]["ex00_demo"])
        self.assertNotIn("skipped", report["test_results"]["ex11_slice"])
        self.assertEqual(report["skipped_tests"], [])
        self.assertEqual(report["summary_run"], "job7")

    def test_another_runs_report_is_replaced(self):
        call(self.suite, {self.ex00}, False, "job7")
        _, printed = call(self.suite, {self.ex11}, True, "job8")
        self.assertIn("replaced, not merged", printed)
        self.assertTrue(self.read()["test_results"]["ex00_demo"].get("skipped"))

    def test_no_token_never_merges(self):
        call(self.suite, {self.ex00}, False, None)
        _, printed = call(self.suite, {self.ex11}, True, None)
        self.assertIn("is not set", printed)

    def test_a_truncated_report_is_replaced_not_fatal(self):
        with open(REPORT, "w") as f:
            f.write('{"test_results": {')
        _, printed = call(self.suite, {self.ex11}, True, "job7")
        self.assertIn("unreadable", printed)
        self.assertEqual(self.read()["summary_run"], "job7")

    def test_a_wrong_shape_report_is_replaced_not_fatal(self):
        # Valid JSON, wrong shape: test_results a list crashed the merge, a
        # string where a list belongs was merged character by character
        # (re-review of #268, 14 Dec 2026).
        for bad in (
            {"summary_run": "job7", "test_results": [1]},
            {"summary_run": "job7", "test_results": {}, "failed_runs": "oops"},
        ):
            with open(REPORT, "w") as f:
                json.dump(bad, f)
            _, printed = call(self.suite, {self.ex11}, True, "job7")
            self.assertIn("malformed", printed)
            self.assertIsInstance(self.read()["failed_runs"], list)

    def test_working_tree_baselines_survive_a_merge(self):
        call(self.suite, {self.ex00}, False, "job7")
        call(self.suite, {self.ex11}, True, "job7")
        self.assertEqual(self.read()["baseline_refs"], [None])

    def test_a_failed_write_leaves_no_temporary_file(self):
        with mock.patch.object(test_suite.os, "replace", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                test_suite.write_json_atomic(REPORT, {"a": 1})
        leftovers = [
            n for n in os.listdir(HERE) if n.startswith(os.path.basename(REPORT) + ".")
        ]
        self.assertEqual(leftovers, [])

    def test_a_non_object_report_is_replaced_not_fatal(self):
        with open(REPORT, "w") as f:
            f.write("[]")
        _, printed = call(self.suite, {self.ex11}, True, "job7")
        self.assertIn("not a JSON object", printed)

    def test_the_write_leaves_no_temporary_file(self):
        call(self.suite, {self.ex00}, False, "job7")
        leftovers = [
            n for n in os.listdir(HERE) if n.startswith(os.path.basename(REPORT) + ".")
        ]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
