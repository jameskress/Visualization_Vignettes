#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_insitu_suite.py -- the in situ suite in the regression harness (#184)
#
# test_suite.py --test_type insitu runs the gray-scott vignettes in
# In_Situ_Vignettes (gs01_..., gs02_..., ...). The C++ adapter tests in the
# same directory (is00_, is01_) run under ctest, not this suite, and must not
# be picked up as vignettes.
#
# Author: James Kress, <james@jameskress.com>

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


class SuiteDirectory(unittest.TestCase):
    def test_insitu_names_the_in_situ_directory(self):
        for name in ("insitu", "InSitu", "In_Situ"):
            self.assertEqual(test_suite.suite_directory_name(name), "In_Situ_Vignettes")

    def test_other_suites_are_unchanged(self):
        self.assertEqual(test_suite.suite_directory_name("VisIt"), "VisIt_Vignettes")
        self.assertEqual(
            test_suite.suite_directory_name("ParaView"), "ParaView_Vignettes"
        )


class Discovery(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        for name in (
            "gs05_dataReduction",
            "gs01_firstInSituImage",
            "gs02_postHocVsInSitu",
            "is00_zeroCopyAdapter",
            "common",
            "ex01_stray",
        ):
            os.makedirs(os.path.join(self.root, name))

    def found(self, test_type):
        return test_suite.discover_vignettes(self.root, test_type)

    def test_insitu_finds_the_gs_vignettes_in_order(self):
        self.assertEqual(
            self.found("insitu"),
            ["gs01_firstInSituImage", "gs02_postHocVsInSitu", "gs05_dataReduction"],
        )

    def test_the_other_suites_still_find_ex_only(self):
        self.assertEqual(self.found("ParaView"), ["ex01_stray"])

    def test_a_gs_vignette_has_a_number(self):
        self.assertEqual(test_suite.extract_example_number("gs05_dataReduction"), 5)


class Identity(unittest.TestCase):
    def test_the_tool_is_insitu(self):
        args = mock.Mock(test_type="insitu", ranks=4, paraview_version="6.2.1")
        build = test_suite.build_identity(
            {"command": ["bash", "run_local.sh"], "launcher": "srun"}, args
        )
        self.assertEqual(build["tool"], "insitu")
        # Pre-review of #269: no ParaView version for the run as a whole, and
        # the simulation's launcher, not bash.
        self.assertIsNone(build["version"])
        self.assertEqual(build["launcher"], "srun")

    def test_paraview_and_visit_unchanged(self):
        for test_type, tool in (("ParaView", "paraview"), ("VisIt", "visit")):
            args = mock.Mock(
                test_type=test_type, ranks=1, paraview_version="6", visit_version="3"
            )
            self.assertEqual(test_suite.build_identity({}, args)["tool"], tool)


class Preflight(unittest.TestCase):
    def test_the_in_situ_suite_has_no_fixture_preflight(self):
        args = mock.Mock(test_type="insitu", test_number=None)
        with mock.patch.object(test_suite.subprocess, "run") as run:
            self.assertTrue(test_suite.preflight(args, []))
        run.assert_not_called()


class EndToEnd(unittest.TestCase):
    """test_suite --test_type insitu on a fake gs99 vignette, recorded."""

    MACHINE = "vv-test-insitu-e2e"

    def setUp(self):
        import stat

        from test_insitu_runner import FAKE_RUN_LOCAL

        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.vignette = os.path.join(self.root, "In_Situ_Vignettes", "gs99_demo")
        os.makedirs(os.path.join(self.vignette, "Testing", "Baseline"))
        script = os.path.join(self.vignette, "run_local.sh")
        with open(script, "w") as fh:
            fh.write(FAKE_RUN_LOCAL)
        os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
        report = os.path.join(
            HERE, "insitu_{0}_summary_report.json".format(self.MACHINE)
        )
        self.addCleanup(lambda: os.path.exists(report) and os.remove(report))
        self.report = report
        # test_suite.main fills module-level run state; leave none behind
        # for the summary tests that run after this one.
        for name in (
            "APPENDED_HISTORIES",
            "FAILED_PASSES",
            "SELECTED_THIS_RUN",
            "SLOW_STORAGE_SEEN",
            "UNPROBED_SEEN",
        ):
            patcher = mock.patch.object(
                test_suite, name, type(getattr(test_suite, name))()
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in (
            "LOCAL_RUN",
            "BASELINE_REF_ROOT",
            "BASELINE_REF_NAME",
            "BASELINE_REF_COMMIT",
        ):
            patcher = mock.patch.object(test_suite, name, getattr(test_suite, name))
            patcher.start()
            self.addCleanup(patcher.stop)

    def main(self, test_type="insitu", *extra):
        with mock.patch("sys.stdout"):
            return test_suite.main(
                [
                    self.root,
                    "--test_type",
                    test_type,
                    "--machine_name",
                    self.MACHINE,
                    "--ranks",
                    "2",
                    "--launcher",
                    "mpiexec",
                ]
                + list(extra)
            )

    # Pre-review of #269 (14 Dec 2026).
    def test_every_spelling_runs(self):
        for spelling in ("In_Situ", "in_situ"):
            with self.subTest(spelling=spelling):
                self.assertEqual(self.main(spelling), 0)

    def test_test_number_is_the_gs_number(self):
        # gs01, gs02, gs05: an index would make 1 run gs02 (a real run, 14 Dec).
        for name in ("gs01_a", "gs05_b"):
            shutil.copytree(
                self.vignette, os.path.join(self.root, "In_Situ_Vignettes", name)
            )
        shutil.rmtree(self.vignette)
        self.assertEqual(self.main("insitu", "--test_number", "5"), 0)
        ran = [
            name
            for name in ("gs01_a", "gs05_b")
            if os.path.isfile(
                os.path.join(
                    self.root, "In_Situ_Vignettes", name, "Testing", "run_result.json"
                )
            )
        ]
        self.assertEqual(ran, ["gs05_b"])
        self.assertNotEqual(self.main("insitu", "--test_number", "3"), 0)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_ctrl_c_on_the_suite_stops_the_run_and_frees_its_lock(self):
        """Third review of #269: the suite killed run_tests 0.25 s after
        Ctrl-C, before run_tests had stopped the run's own process group
        (which the terminal's signal does not reach)."""
        import signal
        import subprocess
        import sys
        import time

        out = os.path.join(self.vignette, "output")
        with open(os.path.join(self.vignette, "run_local.sh"), "w") as fh:
            fh.write(
                "#!/bin/bash\n"
                'OUT="$GS_OUTPUT"; mkdir -p "$OUT"; LOCK="$OUT/.run_local.lock"\n'
                "mkdir \"$LOCK\"; trap 'rm -rf \"$LOCK\"' EXIT; trap 'exit 143' TERM\n"
                "sleep 300 &\n"
                'echo $! > "$OUT/rank.pid"\n'
                "wait\n"
            )
        suite = subprocess.Popen(
            [
                sys.executable,
                os.path.join(HERE, "test_suite.py"),
                self.root,
                "--test_type",
                "insitu",
                "--machine_name",
                self.MACHINE,
                "--ranks",
                "2",
                "--launcher",
                "mpiexec",
                "--no-metrics",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # its own terminal-like process group
        )
        pid_file = os.path.join(out, "rank.pid")
        for _ in range(400):
            if os.path.exists(pid_file) and os.path.getsize(pid_file):
                break
            time.sleep(0.05)
        rank = int(open(pid_file).read())

        def reap():  # run_local.sh exits when its rank does
            try:
                os.kill(rank, signal.SIGKILL)
            except ProcessLookupError:
                pass

        self.addCleanup(reap)
        time.sleep(0.5)  # into the wait, past the sampler's start
        os.killpg(suite.pid, signal.SIGINT)  # as the terminal sends Ctrl-C
        suite.wait(timeout=60)
        self.assertFalse(os.path.exists(os.path.join(out, ".run_local.lock")))
        for _ in range(100):
            try:
                os.kill(rank, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            self.fail("the run's rank was left running after Ctrl-C")

    def test_a_stale_lock_of_this_user_here_does_not_refuse(self):
        import getpass
        import socket
        import subprocess

        dead = subprocess.Popen(["true"])
        dead.wait()
        lock = os.path.join(self.vignette, "output", test_suite.INSITU_LOCK)
        os.makedirs(lock)
        with open(os.path.join(lock, "owner"), "w") as fh:
            fh.write(
                "{0} {1} {2}\n".format(
                    socket.gethostname(), dead.pid, getpass.getuser()
                )
            )
        self.assertEqual(self.main(), 0)

    def test_bless_and_submit_are_refused(self):
        for flag in ("--bless", "--submit"):
            with self.subTest(flag=flag):
                self.assertEqual(self.main("insitu", flag), 2)

    def test_a_sweep_lock_is_not_cleared(self):
        lock = os.path.join(self.vignette, "output", test_suite.INSITU_LOCK)
        os.makedirs(lock)
        keep = os.path.join(self.vignette, "output", "runs", "theirs")
        os.makedirs(keep)
        self.assertNotEqual(self.main(), 0)
        self.assertTrue(os.path.isdir(keep))
        with open(os.path.join(self.vignette, "Testing", "run_result.json")) as fh:
            self.assertIn("another sweep", json.load(fh)["error"])

    def test_the_machine_baseline_is_offered_to_the_validator(self):
        args = test_suite.build_parser().parse_args(
            [self.root, "--test_type", "insitu", "--machine_name", "site-a"]
        )
        cmd, _ = test_suite.build_run_command(self.vignette, args)
        self.assertIn("insitu", cmd[cmd.index("--tool") + 1])
        self.assertIn("--vignette-arg=--baseline-machine=site-a", cmd)

    def test_a_recorded_in_situ_run(self):
        code = self.main()
        history = os.path.join(
            self.vignette,
            "Testing",
            "performance_metrics_{0}.json".format(self.MACHINE),
        )
        with open(history) as fh:
            records = json.load(fh)
        # The history is keyed by each record's timestamp.
        record = records[max(records)]
        self.assertEqual(record["build"]["tool"], "insitu")
        self.assertEqual(record["build"]["launcher"], "mpiexec")
        self.assertEqual(record["build"]["launcher_spec"], "mpiexec")
        self.assertEqual(
            sorted(e["variant"] for e in record["insitu"]), ["ascent", "catalyst"]
        )
        # The record can be submitted (second review of #269).
        import datetime

        import check_submission

        stamp = max(records)
        problems = check_submission.check_new_record(
            self.MACHINE, stamp, record, datetime.datetime.now()
        )
        self.assertEqual(problems, [])
        with open(self.report) as fh:
            summary = json.load(fh)
        self.assertFalse(summary["any_tests_failed"], summary)
        self.assertIn("gs99_demo", summary["test_results"])
        self.assertEqual(code, 0)


class ManageMetrics(unittest.TestCase):
    # Pre-review of #269: in situ histories were invisible to manage_metrics.
    def test_in_situ_histories_are_found_and_filtered(self):
        import manage_metrics

        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        testing = os.path.join(root, "In_Situ_Vignettes", "gs01_first", "Testing")
        os.makedirs(testing)
        path = os.path.join(testing, "performance_metrics_site-a.json")
        with open(path, "w") as fh:
            fh.write("{}")
        files = manage_metrics.discover_history_files(root)
        self.assertEqual(
            [(f.suite, f.vignette) for f in files],
            [("In_Situ_Vignettes", "gs01_first")],
        )
        args = mock.Mock(machine_name=None, test_type="insitu", vignette=None)
        self.assertEqual(len(manage_metrics.filter_history_files(files, args)), 1)


class Submission(unittest.TestCase):
    def test_an_in_situ_history_is_in_a_place_that_is_read(self):
        import check_submission

        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo)
        for vignette in ("gs01_first", "is00_adapter"):
            testing = os.path.join(repo, "In_Situ_Vignettes", vignette, "Testing")
            os.makedirs(testing)
            with open(
                os.path.join(testing, "performance_metrics_site-a.json"), "w"
            ) as fh:
                fh.write("{}")
        ok = os.path.join(
            "In_Situ_Vignettes",
            "gs01_first",
            "Testing",
            "performance_metrics_site-a.json",
        )
        bad = os.path.join(
            "In_Situ_Vignettes",
            "is00_adapter",
            "Testing",
            "performance_metrics_site-a.json",
        )
        self.assertEqual(check_submission.check_file(repo, ok), [])
        self.assertTrue(check_submission.check_file(repo, bad))

    def test_manage_metrics_takes_insitu_on_the_command_line(self):
        import manage_metrics

        args = manage_metrics.build_parser().parse_args(["--test-type", "insitu"])
        self.assertEqual(
            manage_metrics.suite_dir_for(args.test_type), "In_Situ_Vignettes"
        )


if __name__ == "__main__":
    unittest.main()
