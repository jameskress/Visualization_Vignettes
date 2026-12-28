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
import time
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

    def kept(self, token):
        return test_suite.run_report_path(REPORT, "job").replace(
            ".job.", ".{0}.".format(token)
        )

    def reports(self):
        return [n for n in os.listdir(HERE) if n.startswith("VisIt_" + MACHINE)]

    def text(self, name):
        with open(os.path.join(HERE, name)) as f:
            return f.read()

    def fail_run(self, testing):
        with open(os.path.join(testing, test_suite.RUN_RESULT_FILENAME), "w") as f:
            json.dump({"succeeded": False, "returncode": 1}, f)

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

    def test_each_run_merges_into_its_own_report(self):
        # The runbook's case: job B, or a run without a token, starts and
        # finishes before job A's ex11 is run by hand (CodeRabbit on #268).
        for later in ("jobB", None):
            with self.subTest(later=later):
                self.remove_reports()
                call(self.suite, {self.ex00}, False, "jobA")
                call(self.suite, {self.ex00}, False, later)
                for job in ("jobA", later) if later else ("jobA",):
                    call(self.suite, {self.ex11}, True, job)
                    merged = self.read()
                    self.assertEqual(merged["summary_run"], job)
                    self.assertEqual(merged["skipped_tests"], [])
                    self.assertEqual(self.read(self.kept(job)), merged)

    def test_a_run_started_over_forgets_its_first_attempt(self):
        self.fail_run(self.ex00)
        call(self.suite, {self.ex00}, False, "jobA")
        write_result(self.suite, "ex00_demo")
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.read()["failed_runs"], [])

    def main(self, token, *extra):
        """main() for ex11 with --merge-summary; (exit code, what it printed,
        whether it ran the vignette)."""
        vignettes = os.path.join(self.suite, "VisIt_Vignettes")
        os.makedirs(os.path.join(vignettes, "ex11_slice"), exist_ok=True)
        argv = [self.suite, "--test_type", "VisIt", "--machine_name", MACHINE]
        argv += ["--skip-preflight", "--merge-summary", "--test_number", "0"]
        out = io.StringIO()
        env = {test_suite.SUMMARY_RUN_ENV: token or ""}
        with mock.patch.dict(os.environ, env), mock.patch.object(
            test_suite, "LOCAL_RUN", False
        ), mock.patch.object(test_suite, "run_test") as ran, mock.patch.object(
            test_suite, "create_summary_report"
        ), mock.patch.object(
            test_suite, "check_failure", return_value=False
        ), mock.patch.object(
            test_suite, "is_vignette_dir", return_value=True
        ):
            with contextlib.redirect_stdout(out):
                code = test_suite.main(argv + list(extra))
        return code, out.getvalue(), ran.called

    def test_a_call_that_cannot_merge_runs_nothing(self):
        # Refused only at its end, it had appended its records, and repeating
        # it filed ex11 twice under one run id (review of #268).
        good = {"summary_run": "job7", "test_results": {}}
        for token, content, why in (
            (None, good, "is not set"),
            ("wrong", good, "no earlier report"),
            ("job7", "{", "unreadable"),
            ("job7", [], "not a summary report"),
            ("job7", {"summary_run": "job7"}, "not a summary report"),
            ("job7", dict(good, test_results=[1]), "not a summary report"),
            ("job7", dict(good, summary_run="jobB"), "belongs to the run"),
        ):
            for extra in ((), ("--submit",)):
                with self.subTest(why=why, extra=extra):
                    self.remove_reports()
                    with open(self.kept("job7"), "w") as f:
                        f.write(content if content == "{" else json.dumps(content))
                    before = {n: self.text(n) for n in self.reports()}
                    code, printed, ran = self.main(token, *extra)
                    self.assertEqual((code, ran), (2, False))
                    self.assertIn(why, printed)
                    self.assertEqual({n: self.text(n) for n in self.reports()}, before)
        with open(self.kept("job7"), "w") as f:
            json.dump(good, f)
        self.assertEqual(self.main("job7")[::2], (0, True))

    def test_a_report_lost_during_the_call_is_an_error(self):
        call(self.suite, {self.ex00}, False, "jobA")
        before = self.read()
        os.remove(self.kept("jobA"))
        with self.assertRaises(RuntimeError):
            call(self.suite, {self.ex11}, True, "jobA")
        self.assertEqual(self.read(), before)

    def test_a_write_that_fails_loses_no_results(self):
        # CodeRabbit on #268: with only the run's own copy out of date, the
        # next merge brought back results that a later call had replaced.
        call(self.suite, {self.ex00}, False, "jobA")
        self.fail_run(self.ex11)
        real = test_suite.write_json_atomic
        for full in (self.kept("jobA"), REPORT):
            with self.subTest(full=os.path.basename(full)):

                def write(path, data):
                    if path == full:
                        raise OSError(28, "No space left on device")
                    real(path, data)

                before = self.read()
                with mock.patch.object(test_suite, "write_json_atomic", write):
                    with self.assertRaises(OSError):
                        call(self.suite, {self.ex11}, True, "jobA")
                self.assertEqual(self.read(), before)
        # The second time only the shared report was full.
        call(self.suite, {self.ex00}, True, "jobA")
        self.assertEqual(
            [list(entry)[0] for entry in self.read()["failed_runs"]], ["ex11_slice"]
        )

    def test_tokens_make_safe_and_separate_file_names(self):
        def path(token):
            return test_suite.run_report_path("/x/VisIt_m_summary_report.json", token)

        self.assertEqual(path("job-7"), "/x/VisIt_m_summary_report.job-7.json")
        self.assertEqual(os.path.dirname(path("../a b")), "/x")
        self.assertNotEqual(path("j/1"), path("j_1"))
        for long in ("t" * 300, "\u6f22" * 80):
            self.assertLess(len(os.path.basename(path(long)).encode()), 200)
            self.assertNotEqual(path(long), path(long + "t"))

    def test_clean_removes_every_report(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        shared = os.path.join(folder, "VisIt_m_summary_report.json")
        own = test_suite.run_report_path(shared, "job7")
        for name in (shared, own, own + ".12.tmp", shared + ".12.tmp"):
            with open(name, "w") as f:
                f.write("{}")
        with contextlib.redirect_stdout(io.StringIO()):
            test_suite.clean_test_files(folder)
        self.assertEqual(os.listdir(folder), [])

    def test_results_and_lists_agree_on_a_vignette_the_first_call_lacked(self):
        # test_results said ex09 failed; failed_runs was empty (pre-review).
        call(self.suite, {self.ex00}, False, "job7")
        self.failed_ex09()
        report, _ = call(self.suite, {self.ex11}, True, "job7", local=False)
        self.assertFalse(report["test_results"]["ex09_mesh"]["run_succeeded"])
        self.assertEqual([list(e)[0] for e in report["failed_runs"]], ["ex09_mesh"])
        self.assertTrue(report["any_tests_failed"])

    def test_a_call_that_ran_nothing_names_the_runs_own_report(self):
        call(self.suite, {self.ex00}, False, "jobA")
        call(self.suite, {self.ex00}, False, "jobB")
        _, printed = call(self.suite, set(), True, "jobA")
        self.assertIn("unchanged: " + self.kept("jobA"), printed)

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

    def test_a_call_that_ran_nothing_leaves_the_runs_report(self):
        call(self.suite, {self.ex00}, False, "job7")
        with open(REPORT) as f:
            before = f.read()
        returned, printed = call(self.suite, set(), True, "job7")
        with open(REPORT) as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(returned, json.loads(before))
        self.assertIn("ran no vignettes", printed)

    def test_a_call_that_stops_leaves_its_token_and_no_older_report(self):
        # CodeRabbit on #268: the token was printed only after the shared
        # report was written, and a run started over that stopped half way
        # left its first attempt for the ex11 call to merge into.
        vignettes = os.path.join(self.suite, "VisIt_Vignettes")
        write_result(vignettes, "ex00_demo")
        argv = [self.suite, "--test_type", "VisIt", "--machine_name", MACHINE]
        argv += ["--skip-preflight", "--no-metrics"]
        for extra, kept in ((["--merge-summary"], True), ([], False)):
            call(self.suite, {self.ex00}, False, "job7")
            out = io.StringIO()
            in_the_log = []  # what a killed job's log would hold
            out.flush = lambda: in_the_log.append(out.getvalue())
            with self.subTest(extra=extra), mock.patch.dict(
                os.environ, {test_suite.SUMMARY_RUN_ENV: "job7"}
            ), mock.patch.object(test_suite, "LOCAL_RUN", False), mock.patch.object(
                test_suite, "run_test", side_effect=KeyboardInterrupt
            ), contextlib.redirect_stdout(
                out
            ):
                with self.assertRaises(KeyboardInterrupt):
                    test_suite.main(argv + extra)
                self.assertIn("\n  summary_run: job7\n", "".join(in_the_log))
                self.assertEqual(os.path.exists(self.kept("job7")), kept)
                self.assertTrue(os.path.exists(REPORT))

    def test_main_passes_the_option_on(self):
        # Through main(): with merge=False there, every other test passed.
        os.makedirs(os.path.join(self.suite, "VisIt_Vignettes"))
        argv = [self.suite, "--test_type", "VisIt", "--no-metrics"]
        argv.append("--skip-preflight")
        argv += ["--machine_name", MACHINE]
        call(self.suite, {self.ex00}, False, "job7")
        env = mock.patch.dict(os.environ, {test_suite.SUMMARY_RUN_ENV: "job7"})
        env.start()
        self.addCleanup(env.stop)
        # In this order: a call without the option starts the report over.
        for extra, expected in ((["--merge-summary"], True), ([], False)):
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


@unittest.skipIf(os.name == "nt", "--stage-dir is not supported on Windows")
class StagedRunsMerge(unittest.TestCase):
    """The Shaheen VisIt scripts' two calls as they are since #267 and #268:
    both staged (--stage-dir), the second, ex11, with --merge-summary.
    test_suite.py itself, with a stand-in for pvbatch and vignettes that
    write one file; "slow" waits in ex00, or ex11, until it is stopped."""

    VIGNETTE = """
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
name = os.path.basename(here)
os.makedirs(os.path.join(here, "output"), exist_ok=True)
with open(os.path.join(here, "output", "where.txt"), "w") as f:
    f.write(here)
if os.environ.get("SLOW") == name:
    open(os.environ["READY"], "w").close()
    time.sleep(60)
testing = sys.argv[sys.argv.index("--testing-dir") + 1]
with open(os.path.join(testing, name + "_results.json"), "w") as f:
    json.dump({"schema_version": 1, "vignette": name, "status": "ok"}, f)
"""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(self.remove_reports)
        self.repo = os.path.join(self.root, "repo")
        self.stage = os.path.join(self.root, "stage")
        self.ready = os.path.join(self.root, "ready")
        self.report = REPORT.replace("VisIt_", "ParaView_")
        for name in ("ex00_demo", "ex11_slice"):
            home = os.path.join(self.repo, "ParaView_Vignettes", name)
            baseline = os.path.join(home, "Testing", "Baseline")
            os.makedirs(baseline)
            with open(os.path.join(baseline, name + "_results.json"), "w") as f:
                json.dump({"schema_version": 1, "vignette": name, "status": "ok"}, f)
            with open(os.path.join(home, name + ".py"), "w") as f:
                f.write(self.VIGNETTE)
        for name in ("data", "Testing", "bin"):
            os.makedirs(os.path.join(self.repo, name))
        os.mkdir(self.stage, 0o700)  # one others can write to is refused
        pvbatch = os.path.join(self.repo, "bin", "pvbatch")
        with open(pvbatch, "w") as f:
            f.write(
                "#!/bin/bash\n"
                "while [ $# -gt 0 ]; do case $1 in\n"
                "  --version) echo paraview version 6.2.1; exit;;\n"
                '  *.py) exec {0} "$@";;\n'
                "esac; shift; done\n".format(sys.executable)
            )
        os.chmod(pvbatch, 0o755)

    def remove_reports(self):
        for name in os.listdir(HERE):
            if name.startswith("ParaView_" + MACHINE):
                os.remove(os.path.join(HERE, name))

    def suite(self, number, *extra, slow="", token="job7"):
        """One call of the suite, stopped with SIGTERM once the vignette
        `slow` is running: (exit code, what it printed)."""
        argv = [sys.executable, os.path.join(HERE, "test_suite.py"), self.repo]
        argv += ["--test_type", "ParaView", "--machine_name", MACHINE]
        # No launcher: with srun on this machine and no mpirun, "auto" would
        # take srun, and --stage-dir refuses a run that may leave the node.
        argv += ["--launcher", "none", "--skip-preflight", "--no-metrics"]
        argv += ["--stage-dir", self.stage]
        argv += ["--test_number", str(number)] + list(extra)
        env = {k: v for k, v in os.environ.items() if not k.startswith("SLURM_")}
        env.update(
            PARAVIEW_PATH=os.path.join(self.repo, "bin"),
            VV_NO_NODE_TELEMETRY="1",
            VV_SUMMARY_RUN=token,
            SLOW=slow,
            READY=self.ready,
        )
        log = os.path.join(self.root, "log")
        with open(log, "w") as handle:
            proc = subprocess.Popen(
                argv, env=env, cwd=HERE, stdout=handle, stderr=subprocess.STDOUT
            )
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            if slow:
                until = time.time() + 60
                while not os.path.exists(self.ready) and time.time() < until:
                    self.assertIsNone(proc.poll())
                    time.sleep(0.05)
                proc.terminate()
            code = proc.wait(timeout=90)
        with open(log) as handle:
            return code, handle.read()

    def run_report(self):
        with open(test_suite.run_report_path(self.report, "job7")) as f:
            return json.load(f)

    def not_run(self, report):
        return sorted(list(entry)[0] for entry in report["skipped_tests"])

    def ran_on_the_stage(self, name):
        path = os.path.join(self.repo, "ParaView_Vignettes", name, "output")
        with open(os.path.join(path, "where.txt")) as f:
            return f.read().startswith(self.stage + os.sep)

    def test_a_staged_ex11_merges_into_the_runs_report(self):
        code, out = self.suite(0)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.not_run(self.run_report()), ["ex11_slice"])
        code, out = self.suite(1, "--merge-summary")
        self.assertEqual(code, 0, out)
        report = self.run_report()
        self.assertEqual(self.not_run(report), [])
        self.assertEqual(sorted(report["test_results"]), ["ex00_demo", "ex11_slice"])
        for name, status in report["test_results"].items():
            self.assertTrue(status["run_succeeded"], name)
            self.assertTrue(self.ran_on_the_stage(name), name)
        with open(self.report) as f:
            self.assertEqual(json.load(f), report)
        self.assertEqual(os.listdir(self.stage), [])

    def test_a_run_stopped_before_ex11_leaves_no_report_to_merge_into(self):
        # An earlier attempt with this token had finished: it must not stand
        # for the one that was stopped.
        self.assertEqual(self.suite(0)[0], 0)
        code, out = self.suite(0, slow="ex00_demo")
        self.assertEqual(code, 143, out)
        self.assertFalse(
            os.path.exists(test_suite.run_report_path(self.report, "job7"))
        )
        ex11 = os.path.join(self.repo, "ParaView_Vignettes", "ex11_slice")
        code, out = self.suite(1, "--merge-summary")
        self.assertEqual(code, 2, out)
        self.assertIn("Nothing was run", out)
        self.assertFalse(os.path.exists(os.path.join(ex11, "output")))

    def test_a_run_stopped_in_ex11_still_says_ex11_did_not_run(self):
        self.assertEqual(self.suite(0)[0], 0)
        before = self.run_report()
        code, out = self.suite(1, "--merge-summary", slow="ex11_slice")
        self.assertEqual(code, 143, out)
        self.assertEqual(self.run_report(), before)
        self.assertEqual(self.not_run(before), ["ex11_slice"])

    def test_the_staging_scripts_do_both_in_every_call(self):
        # Merging #267 into #268 conflicted on the ex11 line of both scripts:
        # either side alone drops the stage and the stop, or the merge.
        for script in ("shaheen_visit_suite.sbat", "shaheen_ppn_visit_suite.sbat"):
            lines = suite_lines(os.path.join(HERE, script))
            calls = [ln for ln in lines if "python test_suite.py" in ln]
            self.assertEqual(len(calls), 3, script)
            for ln in calls:
                with self.subTest(script=script, call=ln.strip()):
                    self.assertIn('--stage-dir "$STAGE"', ln)
                    self.assertRegex(ln, r"\brun_suite ")
                    ex11 = re.search(r"--test_number 11(\s|$)", ln)
                    self.assertEqual("--merge-summary" in ln, bool(ex11))
                    # ex11 needs the display (independent review of the merge)
                    self.assertEqual("run_with_display.sh" in ln, bool(ex11))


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
tool = a[a.index("--test_type") + 1]
if stub == "refused" and "--merge-summary" in a:
    sys.exit(2)
if stub == "unwritten":
    sys.exit(0)
if stub == "visit" and tool == "VisIt" and "--merge-summary" not in a:
    sys.exit(13)
token = os.environ["VV_SUMMARY_RUN"]
for name in ("", "." + token):
    with open(tool + "_box_summary_report" + name + ".json", "w") as f:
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

    def test_each_exit_code_counts(self):
        self.assertEqual(self.record("visit")[0], 13)
        self.assertEqual(self.record("refused")[0], 2)
        code, out = self.record("unwritten")
        self.assertEqual(out.count("no summary report from this run"), 2, out)
        self.assertEqual(code, 1)

    def test_a_failed_csv_gate_is_listed(self):
        _, out = self.record("csv")
        self.assertEqual(out.count("gates failing on ['ex00_q']"), 2, out)


if __name__ == "__main__":
    unittest.main()
