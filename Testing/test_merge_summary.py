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
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_suite  # noqa: E402
from test_suite_test_lists import scripts_with_lists  # noqa: E402

REPO = os.path.dirname(HERE)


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

    def test_every_kind_of_failure_fails_the_merged_run(self):
        for key in (
            "failed_image_comparisons",
            "failed_text_comparisons",
            "failed_numeric_comparisons",
            "failed_csv_comparisons",
            "failed_runs",
            "significant_performance_changes",
        ):
            with self.subTest(key=key):
                first = dict(self.first, **{key: [{"ex09_m": {}}]})
                merged = test_suite.merge_summary(first, self.second, {"ex11_s"})
                self.assertTrue(merged["any_tests_failed"])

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
        self.assertIsNone(test_suite.merge_decision(mine, "job1"))
        self.assertIn("another run", test_suite.merge_decision(mine, "job2"))
        self.assertIn("another run", test_suite.merge_decision({}, "job1"))
        self.assertIn("not set", test_suite.merge_decision(mine, None))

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


def real_write(path, data):
    """write_json_atomic without replace_file, which a test makes fail."""
    with open(path, "w") as f:
        json.dump(data, f)


def call(suite, selected, merge, token, local=True):
    env = {test_suite.SUMMARY_RUN_ENV: token} if token else {}
    out = io.StringIO()
    with mock.patch.dict(os.environ, env, clear=False):
        if not token:
            os.environ.pop(test_suite.SUMMARY_RUN_ENV, None)
        with mock.patch.object(
            test_suite, "SELECTED_THIS_RUN", set(selected)
        ), mock.patch.object(test_suite, "LOCAL_RUN", local):
            with contextlib.redirect_stdout(out):
                report = test_suite.create_summary_report(
                    suite, "VisIt", MACHINE, False, check_performance=False, merge=merge
                )
    return report, out.getvalue()


class TwoCalls(unittest.TestCase):
    def setUp(self):
        self.suite = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.suite, True)
        self.addCleanup(self.remove_reports)
        self.ex00 = write_result(self.suite, "ex00_demo")
        self.ex11 = write_result(self.suite, "ex11_slice")

    def remove_reports(self):
        for name in os.listdir(HERE):
            if name.startswith("VisIt_" + MACHINE):
                os.remove(os.path.join(HERE, name))

    def read(self, path=REPORT):
        with open(path) as f:
            return json.load(f)

    def test_the_ex11_call_merges_into_its_own_run(self):
        call(self.suite, {self.ex00}, False, "job7")
        _, printed = call(self.suite, {self.ex11}, True, "job7")
        report = self.read()
        self.assertIn("merged into the earlier report", printed)
        self.assertNotIn("WARNING", printed)
        self.assertNotIn("skipped", report["test_results"]["ex00_demo"])
        self.assertNotIn("skipped", report["test_results"]["ex11_slice"])
        self.assertEqual(report["skipped_tests"], [])
        self.assertEqual(report["summary_run"], "job7")

    def test_another_runs_report_is_left_alone(self):
        call(self.suite, {self.ex00}, False, "job7")
        before = self.read()
        _, printed = call(self.suite, {self.ex11}, True, "job8")
        self.assertIn("not merged", printed)
        self.assertEqual(self.read(), before)
        report = self.read(self.kept("job8+refused"))
        self.assertTrue(report["test_results"]["ex00_demo"].get("skipped"))
        self.assertIn("another run", report["merge_not_done"])
        self.assertTrue(report["any_tests_failed"])

    def test_two_jobs_each_get_their_own_ex11(self):
        # Job B finished before job A's ex11 was run by hand (CodeRabbit on
        # #268): each call merges into its own run, whatever came last.
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex00}, False, "jobB")
        for job in ("jobA", "jobB"):
            call(self.suite, {self.ex11}, True, job)
            merged = self.read()
            self.assertEqual(merged["summary_run"], job)
            self.assertNotIn("merge_not_done", merged)
            self.assertEqual(merged["skipped_tests"], [])
            self.assertFalse(os.path.exists(self.kept(job)))

    def kept(self, token):
        return os.path.join(
            HERE, "VisIt_{0}.{1}_summary_report.json".format(MACHINE, token)
        )

    def test_a_later_jobs_first_call_keeps_an_unfinished_report(self):
        # The runbook's case: job B starts and finishes before job A's ex11 is
        # run by hand. B's ordinary first call wrote over A's report.
        for later in ("jobB", None):
            with self.subTest(later=later):
                call(self.suite, {self.ex00}, False, "jobA")
                call(self.suite, {self.ex00}, False, later)
                self.assertTrue(os.path.isfile(self.kept("jobA")))
                call(self.suite, {self.ex11}, True, "jobA")
                merged = self.read()
                self.assertEqual(merged["summary_run"], "jobA")
                self.assertNotIn("merge_not_done", merged)
                self.assertFalse(os.path.exists(self.kept("jobA")))

    def test_a_complete_report_is_replaced_not_kept(self):
        call(self.suite, {self.ex00, self.ex11}, False, "jobA")
        self.assertEqual(self.read()["skipped_tests"], [])
        call(self.suite, {self.ex00}, False, "jobB")
        self.assertFalse(os.path.exists(self.kept("jobA")))

    def test_a_run_started_over_forgets_its_first_attempt(self):
        with open(os.path.join(self.ex00, test_suite.RUN_RESULT_FILENAME), "w") as f:
            json.dump({"succeeded": False, "returncode": 1}, f)
        call(self.suite, {self.ex00}, False, "jobA")
        write_result(self.suite, "ex00_demo")
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.read()["failed_runs"], [])
        # Its vignettes all run at once: no copy is left either.
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex00, self.ex11}, False, "jobA")
        self.assertFalse(os.path.exists(self.kept("jobA")))

    def test_results_and_lists_agree_on_a_vignette_the_first_call_lacked(self):
        # test_results said ex09 failed; failed_runs was empty (pre-review).
        call(self.suite, {self.ex00}, False, "job7")
        self.failed_ex09()
        report, _ = call(self.suite, {self.ex11}, True, "job7", local=False)
        self.assertFalse(report["test_results"]["ex09_mesh"]["run_succeeded"])
        self.assertEqual([list(e)[0] for e in report["failed_runs"]], ["ex09_mesh"])
        self.assertTrue(report["any_tests_failed"])

    def test_a_refused_merge_keeps_a_finished_report(self):
        # The runbook's recipe with the wrong job's token, or none; the call
        # repeated; and a finished report that has no token itself.
        for owner in ("jobB", None):
            for token in ("wrong", None):
                with self.subTest(owner=owner, token=token):
                    self.remove_reports()
                    call(self.suite, {self.ex00, self.ex11}, False, owner)
                    before = self.read()
                    kept = self.kept((token or "") + "+refused")
                    for _ in range(3):
                        _, printed = call(self.suite, {self.ex11}, True, token)
                        self.assertEqual(self.read(), before)
                        self.assertIn("merge_not_done", self.read(kept))
                        self.assertIn("saved at: " + kept, printed)

    def test_the_right_token_after_a_wrong_one_merges_fully(self):
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex11}, True, "wrong")
        call(self.suite, {self.ex11}, True, "jobA")
        self.assertNotIn("merge_not_done", self.read())
        self.assertEqual(self.read()["skipped_tests"], [])

    def refuse(self):
        """One failed read of the run's reports, or a field that changed type
        between the calls. The refused calls' own file stays readable."""

        def problem(earlier, later):
            marked = earlier.get("merge_not_done")
            return None if marked else "malformed (a test)"

        return mock.patch.object(test_suite, "shape_problem", problem)

    def fail(self, testing):
        with open(os.path.join(testing, test_suite.RUN_RESULT_FILENAME), "w") as f:
            json.dump({"succeeded": False, "returncode": 1}, f)

    def failed(self, report):
        return [list(entry)[0] for entry in report["failed_runs"]]

    def test_a_refused_merge_keeps_the_runs_own_report(self):
        # One failed read, or a field that changed type between the calls.
        for others in ((), ("jobB",)):
            with self.subTest(others=others):
                self.remove_reports()
                call(self.suite, {self.ex00}, False, "jobA")
                full = self.read(self.kept("jobA"))
                for other in others:
                    call(self.suite, {self.ex00}, False, other)
                with self.refuse():
                    call(self.suite, {self.ex11}, True, "jobA")
                self.assertEqual(self.read(self.kept("jobA")), full)
                call(self.suite, {self.ex11}, True, "jobA")
                merged = self.read()
                self.assertNotIn("merge_not_done", merged)
                self.assertNotIn("skipped", merged["test_results"]["ex00_demo"])

    def test_a_failure_in_a_refused_call_is_not_lost(self):
        # Also when a second call is refused, and when the shared report is
        # another run's.
        ex05 = write_result(self.suite, "ex05_x")
        ex07 = write_result(self.suite, "ex07_y")
        self.fail(self.ex11)
        for other in (None, "jobB"):
            with self.subTest(other=other):
                self.remove_reports()
                call(self.suite, {self.ex00}, False, "jobA")
                if other:
                    call(self.suite, {self.ex00}, False, other)
                with self.refuse():
                    call(self.suite, {self.ex11}, True, "jobA")
                    call(self.suite, {ex05}, True, "jobA")
                call(self.suite, {ex07}, True, "jobA")
                merged = self.read()
                self.assertEqual(self.failed(merged), ["ex11_slice"])
                self.assertTrue(merged["any_tests_failed"])
                self.assertNotIn("merge_not_done", merged)
                self.assertEqual(merged["skipped_tests"], [])
                self.assertFalse(os.path.exists(self.kept("jobA+refused")))

    def test_an_older_refused_pass_does_not_replace_a_failure(self):
        ex05 = write_result(self.suite, "ex05_x")
        call(self.suite, {self.ex00}, False, "jobA")
        with self.refuse():
            call(self.suite, {self.ex11}, True, "jobA")
        self.fail(self.ex11)
        real = test_suite.write_json_atomic

        def cut_short(path, data):
            if path == REPORT:
                raise KeyboardInterrupt
            real(path, data)

        with mock.patch.object(test_suite, "write_json_atomic", cut_short):
            with self.assertRaises(KeyboardInterrupt):
                call(self.suite, {self.ex11}, True, "jobA")
        call(self.suite, {ex05}, True, "jobA")
        self.assertEqual(self.failed(self.read()), ["ex11_slice"])

    def test_a_failure_in_a_refused_repeat_is_not_dropped(self):
        # ex11 had passed; repeated, it failed in a call that was refused.
        ex05 = write_result(self.suite, "ex05_x")
        call(self.suite, {self.ex00, self.ex11}, False, "jobA")
        self.fail(self.ex11)
        with self.refuse():
            call(self.suite, {self.ex11}, True, "jobA")
        call(self.suite, {ex05}, True, "jobA")
        self.assertEqual(self.failed(self.read()), ["ex11_slice"])
        self.assertTrue(self.read()["any_tests_failed"])
        # Repeated once more and passed, it is a pass.
        write_result(self.suite, "ex11_slice")
        call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.failed(self.read()), [])

    def test_every_gate_counts_as_a_failure(self):
        for key in ("run_succeeded", "csv_comparison_passed"):
            self.assertTrue(test_suite.failed(dict(OK, **{key: False})))
        self.assertFalse(test_suite.failed(OK))
        self.assertFalse(test_suite.failed(dict(OK, csv_comparison_passed=None)))

    def test_a_run_started_over_and_cut_short_forgets_too(self):
        call(self.suite, {self.ex00}, False, "jobA")
        with self.refuse():
            call(self.suite, {self.ex11}, True, "jobA")
        with mock.patch.object(
            test_suite, "write_json_atomic", side_effect=KeyboardInterrupt
        ):
            with self.assertRaises(KeyboardInterrupt):
                call(self.suite, {self.ex00}, False, "jobA")
        self.assertFalse(os.path.exists(self.kept("jobA+refused")))

    def test_a_report_that_cannot_be_opened_is_not_replaced(self):
        call(self.suite, {self.ex00, self.ex11}, False, "jobB")
        before = self.read()
        real = open

        def deny(path, *args, **kwargs):
            if path == REPORT and not args:
                raise PermissionError(13, "Permission denied")
            return real(path, *args, **kwargs)

        with mock.patch("builtins.open", deny):
            _, printed = call(self.suite, {self.ex11}, True, "jobA")
        self.assertIn("stays", printed)
        self.assertEqual(self.read(), before)

    def test_a_refused_file_that_cannot_be_written(self):
        call(self.suite, {self.ex00}, False, "jobB")
        before = self.read()
        real = test_suite.write_json_atomic

        def write(path, data):
            if test_suite.REFUSED in path:
                raise OSError(28, "No space left on device")
            real(path, data)

        with mock.patch.object(test_suite, "write_json_atomic", write):
            _, printed = call(self.suite, {self.ex11}, True, "wrong")
        self.assertIn("NOT saved", printed)
        self.assertEqual(self.read(), before)

    def test_the_only_copy_that_cannot_be_moved_stays(self):
        call(self.suite, {self.ex00, self.ex11}, False, "jobA")
        before = self.read()
        with self.refuse(), mock.patch.object(
            test_suite, "replace_file", side_effect=PermissionError(13, "in use")
        ), mock.patch.object(
            test_suite,
            "write_json_atomic",
            real_write,
        ):
            _, printed = call(self.suite, {self.ex11}, True, "jobA")
        self.assertIn("stays as it is", printed)
        self.assertEqual(self.read(), before)

    def test_an_own_copy_is_not_replaced_by_the_shared_report(self):
        call(self.suite, {self.ex00}, False, "jobA")
        with open(self.kept("jobA"), "w") as f:
            json.dump({"mine": 1}, f)
        with self.refuse():
            call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.read(self.kept("jobA")), {"mine": 1})

    def test_a_refused_call_forgotten_by_a_run_started_over(self):
        call(self.suite, {self.ex00}, False, "jobA")
        with self.refuse():
            call(self.suite, {self.ex11}, True, "jobA")
        call(self.suite, {self.ex00}, False, "jobA")
        ex05 = write_result(self.suite, "ex05_x")
        call(self.suite, {ex05}, True, "jobA")
        self.assertTrue(self.read()["test_results"]["ex11_slice"].get("not_run"))

    def test_another_runs_refused_results_are_not_taken_in(self):
        call(self.suite, {self.ex00}, False, "jobA")
        test_suite.write_json_atomic(
            self.kept("jobA+refused"),
            report({"ex11_slice": OK}, summary_run="jobB", merge_not_done="x"),
        )
        ex05 = write_result(self.suite, "ex05_x")
        call(self.suite, {ex05}, True, "jobA")
        self.assertTrue(self.read()["test_results"]["ex11_slice"].get("not_run"))

    def test_a_full_disk_does_not_delete_the_only_copy(self):
        # Shared report: jobB's. Neither write of jobA's merge fits.
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex00}, False, "jobB")
        full = self.read(self.kept("jobA"))
        with mock.patch.object(
            test_suite, "write_json_atomic", side_effect=OSError(28, "No space left")
        ):
            with self.assertRaises(OSError):
                call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.read(self.kept("jobA")), full)
        call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.read()["skipped_tests"], [])
        self.assertNotIn("merge_not_done", self.read())

    def test_a_copy_left_behind_holds_the_latest_results(self):
        # The finished run's copy could not be removed; without ex11's failure
        # in it, a repeated ex00 made the run read as passed.
        call(self.suite, {self.ex00}, False, "jobA")
        self.fail(self.ex11)
        with mock.patch.object(test_suite.os, "remove", side_effect=PermissionError):
            call(self.suite, {self.ex11}, True, "jobA")
        self.assertTrue(os.path.exists(self.kept("jobA")))
        call(self.suite, {self.ex00}, True, "jobA")
        self.assertEqual(self.failed(self.read()), ["ex11_slice"])
        self.assertTrue(self.read()["any_tests_failed"])

    def test_a_corrupt_own_copy_does_not_block_the_run(self):
        call(self.suite, {self.ex00}, False, "jobA")
        with open(self.kept("jobA"), "w") as f:
            f.write("{")
        call(self.suite, {self.ex11}, True, "jobA")
        self.assertNotIn("merge_not_done", self.read())
        self.assertEqual(self.read()["skipped_tests"], [])

        # With no good one either, the reason is its own copy's.
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex00}, False, "jobB")
        with open(self.kept("jobA"), "w") as f:
            f.write("{")
        merged, _ = call(self.suite, {self.ex11}, True, "jobA")
        self.assertIn("unreadable", merged["merge_not_done"])

    def test_a_finished_runs_only_report_survives_a_failed_read(self):
        call(self.suite, {self.ex00, self.ex11}, False, "jobA")
        full = self.read()
        with self.refuse():
            call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.read(self.kept("jobA")), full)
        call(self.suite, {self.ex11}, True, "jobA")
        self.assertNotIn("merge_not_done", self.read())
        self.assertNotIn("skipped", self.read()["test_results"]["ex00_demo"])

    def test_a_call_that_ran_nothing_names_the_runs_own_report(self):
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex00}, False, "jobB")
        _, printed = call(self.suite, set(), True, "jobA")
        self.assertIn("unchanged: " + self.kept("jobA"), printed)

    def test_a_skip_by_design_does_not_leave_a_file_per_run(self):
        # ex06 without its download is skipped in every run, finished or not.
        ex06 = write_result(self.suite, "ex06_big")
        with open(os.path.join(ex06, test_suite.RUN_RESULT_FILENAME), "w") as f:
            json.dump({"succeeded": True, "skipped": True, "skip_reason": "no data"}, f)
        for job in ("jobA", "jobB"):
            call(self.suite, {self.ex00, ex06}, False, job)
            call(self.suite, {self.ex11}, True, job)
            self.assertEqual(self.read()["skipped_tests"], [{"ex06_big": "no data"}])
        self.assertFalse(os.path.exists(self.kept("jobA")))

    def test_a_copy_that_cannot_be_written_or_removed_is_not_fatal(self):
        call(self.suite, {self.ex00}, False, "jobA")
        real = test_suite.write_json_atomic

        def write(path, data):
            if path == self.kept("jobA"):
                raise OSError(28, "No space left on device")
            real(path, data)

        with mock.patch.object(test_suite, "write_json_atomic", write):
            _, printed = call(self.suite, {self.ex00}, False, "jobA")
        self.assertIn("could not write", printed)
        # The older copy is out of date, so nothing merges into it.
        self.assertFalse(os.path.exists(self.kept("jobA")))
        call(self.suite, {self.ex00}, False, "jobA")
        with mock.patch.object(test_suite.os, "remove", side_effect=PermissionError):
            _, printed = call(self.suite, {self.ex11}, True, "jobA")
        self.assertIn("could not remove", printed)
        self.assertNotIn("merge_not_done", self.read())

    def test_tokens_make_safe_and_separate_file_names(self):
        def path(token):
            return test_suite.run_report_path("/x/VisIt_m_summary_report.json", token)

        self.assertEqual(path("job-7"), "/x/VisIt_m.job-7_summary_report.json")
        self.assertEqual(os.path.dirname(path("../a b")), "/x")
        self.assertNotEqual(path("j/1"), path("j_1"))
        self.assertLess(len(os.path.basename(path("t" * 300))), 200)
        self.assertNotEqual(path("t" * 300), path("t" * 301))
        refused = test_suite.run_report_path(
            "/x/VisIt_m_summary_report.json", "a", test_suite.REFUSED
        )
        self.assertNotEqual(refused, path("a" + test_suite.REFUSED))

    def failed_ex09(self):
        old = write_result(self.suite, "ex09_mesh")
        with open(os.path.join(old, test_suite.RUN_RESULT_FILENAME), "w") as f:
            json.dump({"succeeded": False, "returncode": 1}, f)

    def test_a_dropped_failure_does_not_fail_the_run(self):
        # --generate-metrics reads the old result of a vignette it did not
        # select; the merge drops that entry, so its failure goes too.
        self.failed_ex09()
        call(self.suite, {self.ex00}, False, "job7")
        report, _ = call(self.suite, {self.ex11}, True, "job7", local=False)
        self.assertEqual(report["failed_runs"], [])
        self.assertFalse(report["any_tests_failed"])

    def test_no_earlier_report_is_said_in_the_report(self):
        # The first call died before writing one: the ex11-only report must
        # not read as the whole run's (pre-review of #268, 28 Dec 2026).
        _, printed = call(self.suite, {self.ex11}, True, "job7")
        report = self.read()
        self.assertIn("WARNING", printed)
        self.assertIn("no earlier report", report["merge_not_done"])
        self.assertTrue(report["any_tests_failed"])
        # Still marked after a later call of the same run merges into it.
        call(self.suite, {self.ex00}, True, "job7")
        report = self.read()
        self.assertIn("no earlier report", report["merge_not_done"])
        self.assertTrue(report["any_tests_failed"])

    def test_a_call_that_ran_nothing_leaves_the_runs_report(self):
        call(self.suite, {self.ex00}, False, "job7")
        with open(REPORT) as f:
            before = f.read()
        returned, printed = call(self.suite, set(), True, "job7")
        with open(REPORT) as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(returned, json.loads(before))
        self.assertIn("ran no vignettes", printed)

    def test_the_token_is_printed(self):
        _, printed = call(self.suite, {self.ex00}, False, "job7")
        self.assertIn("summary_run: job7", printed)

    def test_main_passes_the_option_on(self):
        # Through main(): with merge=False there, every other test passed.
        os.makedirs(os.path.join(self.suite, "VisIt_Vignettes"))
        argv = [self.suite, "--test_type", "VisIt", "--no-metrics"]
        argv.append("--skip-preflight")
        for extra, expected in (([], False), (["--merge-summary"], True)):
            with mock.patch.object(
                test_suite, "create_summary_report"
            ) as create, contextlib.redirect_stdout(io.StringIO()):
                # main() sets LOCAL_RUN; patched, it is put back afterwards.
                with mock.patch.object(test_suite, "LOCAL_RUN", False):
                    test_suite.main(argv + extra)
            self.assertIs(create.call_args[1]["merge"], expected)

    def test_a_locked_report_is_tried_again(self):
        real, calls = os.replace, []

        def busy_once(source, target):
            calls.append(target)
            if len(calls) == 1:
                raise PermissionError("in use")
            real(source, target)

        with mock.patch.object(test_suite.os, "replace", busy_once):
            with mock.patch.object(test_suite.time, "sleep"):
                test_suite.write_json_atomic(REPORT, {"a": 1})
        self.assertEqual((len(calls), self.read()), (2, {"a": 1}))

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
            {"summary_run": "job7"},
            {"summary_run": "job7", "test_results": [1]},
            {"summary_run": "job7", "test_results": {}, "failed_runs": "oops"},
            {"summary_run": "job7", "test_results": {}, "any_tests_failed": []},
        ):
            self.remove_reports()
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


def suite_lines(path):
    """The script's lines, continuations joined, comments dropped."""
    with open(path, encoding="utf-8") as handle:
        text = handle.read().replace("\\\n", " ")
    return [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]


class ScriptsMerge(unittest.TestCase):
    """Every script with a separate ex11 call sets the token before its first
    call and merges that call. With both dropped from all seven scripts every
    other test stayed green (pre-review of #268, 28 Dec 2026)."""

    def test_the_separate_ex11_call_merges(self):
        checked = []
        for script in scripts_with_lists(REPO):
            lines = suite_lines(os.path.join(REPO, script))
            calls = [
                (n, ln)
                for n, ln in enumerate(lines)
                if re.search(r"python3?( -E)? test_suite\.py", ln)
            ]
            ex11 = [c for c in calls if re.search(r"--test_number 11(\s|$)", c[1])]
            if not ex11:
                continue
            checked.append(script)
            with self.subTest(script=script):
                for call_ in calls:
                    self.assertEqual("--merge-summary" in call_[1], call_ in ex11)
                exports = [
                    n for n, ln in enumerate(lines) if "export VV_SUMMARY_RUN" in ln
                ]
                self.assertTrue(exports and exports[0] < calls[0][0])
        self.assertGreaterEqual(len(checked), 7)


@unittest.skipIf(os.name == "nt", "a bash script")
class Recorder(unittest.TestCase):
    """record_local_run.sh run for real, with stand-ins for the tools. When
    the suite stopped at the preflight it printed an earlier run's report as
    this run's, "gates failing on none", and exited 0 (28 Dec 2026)."""

    SUITE = r"""
import json, os, sys
a = sys.argv
stub = os.environ["STUB"]
if stub == "stop":
    sys.exit(2)
ok = {k + "_comparison_passed": True for k in ("image", "text", "numeric", "csv")}
ok["run_succeeded"] = True
if stub == "csv":
    ok["csv_comparison_passed"] = False
report = {"summary_run": os.environ["VV_SUMMARY_RUN"], "test_results": {"ex00_q": ok}}
if stub == "incomplete":
    report["merge_not_done"] = "there is no earlier report"
tool = a[a.index("--test_type") + 1]
with open(tool + "_box_summary_report.json", "w") as f:
    json.dump(report, f)
"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        with open(os.path.join(HERE, "record_local_run.sh")) as handle:
            recorder = handle.read()
        old = {"summary_run": "OLD", "test_results": {}}  # an earlier run's
        for name, text in (
            ("Testing/record_local_run.sh", recorder),
            ("Testing/test_suite.py", self.SUITE),
            ("Testing/manage_metrics.py", ""),
            ("Testing/ParaView_box_summary_report.json", json.dumps(old)),
            ("Testing/VisIt_box_summary_report.json", json.dumps(old)),
            ("Scripts/run_with_display.sh", '#!/bin/bash\n"$@"\n'),
            ("bin/pvbatch", "#!/bin/bash\necho paraview version 6.2.1\n"),
            ("bin/visit", "#!/bin/bash\necho The current version is 3.5.0.\n"),
        ):
            path = os.path.join(self.root, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as handle:
                handle.write(text)
            os.chmod(path, 0o755)

    def record(self, stub):
        tools = os.path.join(self.root, "bin")
        script = os.path.join(self.root, "Testing", "record_local_run.sh")
        done = subprocess.run(
            ["bash", script, "id", "box"],
            env=dict(os.environ, PARAVIEW_PATH=tools, VISIT_PATH=tools, STUB=stub),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=60,
        )
        return done.returncode, done.stdout

    def test_a_suite_that_stops_is_not_reported_as_the_earlier_run(self):
        code, out = self.record("stop")
        self.assertNotIn("gates failing on none", out)
        self.assertEqual(out.count("no summary report from this run"), 2, out)
        self.assertEqual(code, 2)

    def test_an_earlier_runs_report_is_not_deleted(self):
        # That run may still have its ex11 to come; test_suite.py keeps it.
        self.record("stop")
        with open(
            os.path.join(self.root, "Testing", "VisIt_box_summary_report.json")
        ) as f:
            self.assertEqual(json.load(f)["summary_run"], "OLD")

    def test_a_run_that_passes(self):
        code, out = self.record("pass")
        self.assertEqual(out.count("gates failing on none"), 2, out)
        self.assertEqual(code, 0)

    def test_a_failed_csv_gate_is_listed(self):
        _, out = self.record("csv")
        self.assertEqual(out.count("gates failing on ['ex00_q']"), 2, out)

    def test_an_incomplete_report_says_so(self):
        code, out = self.record("incomplete")
        self.assertEqual(out.count("INCOMPLETE"), 2, out)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
