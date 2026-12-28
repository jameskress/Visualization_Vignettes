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
import signal
import subprocess
import sys
import tempfile
import time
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
        self.report = os.path.join(
            HERE, "insitu_{0}_summary_report.json".format(self.MACHINE)
        )
        # One per spelling of the test type.
        for spelling in ("insitu", "In_Situ", "in_situ"):
            self.addCleanup(
                lambda path: os.path.exists(path) and os.remove(path),
                os.path.join(
                    HERE,
                    "{0}_{1}_summary_report.json".format(spelling, self.MACHINE),
                ),
            )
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

    def start_suite(self, root):
        """test_suite.py on a copy of the tree, whose run holds the sweep
        lock and has a rank that ignores SIGTERM; returns it, the rank's pid
        and the lock."""
        shutil.copytree(self.root, root)
        vignette = os.path.join(root, "In_Situ_Vignettes", "gs99_demo")
        out = os.path.join(vignette, "output")
        with open(os.path.join(vignette, "run_local.sh"), "w") as fh:
            fh.write(
                "#!/bin/bash\n"
                'OUT="$GS_OUTPUT"; mkdir -p "$OUT"; LOCK="$OUT/.run_local.lock"\n'
                "mkdir \"$LOCK\"; trap 'rm -rf \"$LOCK\"' EXIT; trap 'exit 143' TERM\n"
                "bash -c 'trap \"\" TERM; sleep 300' &\n"
                'echo $! > "$OUT/rank.pid"\n'
                "wait\n"
            )
        suite = subprocess.Popen(
            [
                sys.executable,
                os.path.join(HERE, "test_suite.py"),
                root,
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
        return (
            suite,
            os.path.join(out, "rank.pid"),
            os.path.join(out, ".run_local.lock"),
        )

    @staticmethod
    def running(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_stopping_the_suite_stops_the_run_and_frees_its_lock(self):
        """However the suite is stopped: by the terminal, which signals its
        whole group but not the run's own, or by a signal to it alone. The
        rank ignores SIGTERM, so run_tests needs its whole grace, and the
        suite must wait for it."""
        # Side by side, as each takes the grace.
        cases = {
            "Ctrl-C": lambda p: os.killpg(p.pid, signal.SIGINT),
            "closed terminal": lambda p: os.killpg(p.pid, signal.SIGHUP),
            "SIGTERM to the suite": lambda p: p.send_signal(signal.SIGTERM),
            "SIGINT to the suite": lambda p: p.send_signal(signal.SIGINT),
        }
        parent = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, parent, True)
        started = {
            name: self.start_suite(os.path.join(parent, str(i)))
            for i, name in enumerate(cases)
        }
        ranks = {}
        for name, (suite, pid_file, _) in started.items():
            for _ in range(400):
                if os.path.exists(pid_file) and os.path.getsize(pid_file):
                    break
                time.sleep(0.05)
            with open(pid_file) as fh:
                ranks[name] = int(fh.read())
        time.sleep(0.5)  # into the wait, past the sampler's start
        for name, stop in cases.items():
            stop(started[name][0])
        for name, (suite, _, lock) in started.items():
            with self.subTest(stopped_by=name):
                self.assertNotEqual(suite.wait(timeout=60), 0)
                deadline = time.time() + 3
                while self.running(ranks[name]) and time.time() < deadline:
                    time.sleep(0.05)
                left = self.running(ranks[name])
                if left:
                    os.kill(ranks[name], signal.SIGKILL)
                self.assertFalse(left, "the run's rank was left running")
                self.assertFalse(os.path.exists(lock))

    def test_the_other_suites_launch_as_they_always_did(self):
        args = mock.Mock(test_type="ParaView")
        with mock.patch.object(
            test_suite, "build_run_command", return_value=(["x"], __file__)
        ), mock.patch.object(
            test_suite.subprocess, "Popen"
        ) as popen, mock.patch.object(
            test_suite.subprocess, "run", return_value=mock.Mock(returncode=0)
        ) as run:
            test_suite.run_local_test(self.vignette, args)
        run.assert_called_once()
        popen.assert_not_called()

    def records(self):
        history = os.path.join(
            self.vignette,
            "Testing",
            "performance_metrics_{0}.json".format(self.MACHINE),
        )
        with open(history) as fh:
            found = json.load(fh)
        return [found[key] for key in sorted(found)]

    def test_a_killed_run_is_not_the_run_before_it(self):
        # run_tests.py ended by SIGTERM or SIGKILL writes no result, and the
        # last run's was read as its own: recorded as passed (pre-review).
        self.assertEqual(self.main(), 0)
        kill = "#!/bin/bash\nkill -{0} $PPID\nsleep 1\n"
        for sig in ("KILL", "TERM"):
            with self.subTest(sig=sig):
                with open(os.path.join(self.vignette, "run_local.sh"), "w") as fh:
                    fh.write(kill.format(sig))
                self.assertNotEqual(self.main(), 0)
                last = self.records()[-1]
                self.assertIs(last["run_succeeded"], False)
                self.assertFalse(last.get("insitu"))

    def test_a_nonzero_exit_outranks_a_result_that_says_passed(self):
        # run_tests.py crashed after its first, provisional write.
        for test_type in ("insitu", "ParaView"):
            with self.subTest(test_type=test_type):

                def launch(*_, **__):
                    with open(
                        os.path.join(self.vignette, "Testing", "run_result.json"), "w"
                    ) as fh:
                        json.dump({"succeeded": True, "returncode": 0}, fh)
                    return mock.Mock(returncode=1)

                with mock.patch.object(
                    test_suite, "build_run_command", return_value=(["x"], __file__)
                ), mock.patch.object(
                    test_suite, "run_and_stop", launch
                ), mock.patch.object(
                    test_suite.subprocess, "run", launch
                ):
                    result = test_suite.run_local_test(
                        self.vignette, mock.Mock(test_type=test_type)
                    )
                self.assertIs(result["succeeded"], False)
                self.assertIn("exited 1", result["error"])

    def test_a_skip_is_recorded_as_one(self):
        with mock.patch.dict(os.environ, FAKE_STATUS="skipped"):
            self.assertEqual(self.main("insitu", "--no-metrics"), 0)
        with open(os.path.join(self.vignette, "Testing", "run_result.json")) as fh:
            result = json.load(fh)
        self.assertIs(result["skipped"], True)
        self.assertIs(result["succeeded"], True)
        with open(self.report) as fh:
            self.assertIn("skip", json.dumps(json.load(fh)).lower())

    def test_the_suites_own_image_comparison_stays_out(self):
        # The validator has judged the images and the numbers, on its own
        # limits.
        for name in ("compare_images", "compare_csv_extracts"):
            with self.subTest(name=name), mock.patch.object(
                test_suite, name
            ) as compare:
                self.assertEqual(self.main(), 0)
                compare.assert_not_called()

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_run_tests_that_will_not_stop_is_killed(self):
        code = "import signal,time;signal.signal(15,signal.SIG_IGN);print(1,flush=True);time.sleep(60)"
        started = []

        class Popen(subprocess.Popen):
            def __init__(self, *a, **k):
                super(Popen, self).__init__(*a, stdout=subprocess.PIPE, **k)
                self.stdout.readline()
                started.append(self)

            def wait(self, timeout=None):
                if timeout is None and not self.told:
                    self.told = True
                    raise KeyboardInterrupt
                return super(Popen, self).wait(timeout)

            told = False

        with mock.patch.object(
            test_suite.subprocess, "Popen", Popen
        ), mock.patch.object(test_suite, "GROUP_STOP_GRACE", -4), self.assertRaises(
            KeyboardInterrupt
        ):
            test_suite.run_and_stop([sys.executable, "-c", code], os.environ.copy())
        started[0].stdout.close()
        self.assertEqual(started[0].returncode, -signal.SIGKILL)

    @unittest.skipUnless(hasattr(signal, "raise_signal"), "Python 3.8")
    def test_a_signal_while_run_tests_starts_waits_for_its_pid(self):
        # Raised inside Popen, it would leave run_tests.py and its ranks
        # running with nobody to stop them.
        started = []

        class Popen(subprocess.Popen):
            def __init__(self, *a, **k):
                super(Popen, self).__init__(*a, **k)
                started.append(self)
                signal.raise_signal(signal.SIGTERM)

        def finish():
            started[0].kill()
            started[0].wait()

        with mock.patch.object(
            test_suite.subprocess, "Popen", Popen
        ), self.assertRaises(SystemExit):
            test_suite.run_and_stop(["sleep", "60"], os.environ.copy())
        self.addCleanup(finish)
        self.assertEqual(started[0].returncode, -signal.SIGTERM)

    def test_on_windows_a_lock_s_owner_is_not_signalled(self):
        # Signal 0 is no question there: it is Ctrl-C.
        import getpass
        import socket

        lock = os.path.join(self.root, "lock")
        os.makedirs(lock)
        with open(os.path.join(lock, "owner"), "w") as fh:
            fh.write("{0} 4242 {1}\n".format(socket.gethostname(), getpass.getuser()))
        with mock.patch.object(test_suite.sys, "platform", "win32"), mock.patch.object(
            test_suite.os, "kill"
        ) as kill:
            self.assertFalse(test_suite.insitu_lock_stale(lock))
        kill.assert_not_called()

    def test_a_lock_owner_that_cannot_be_asked_about_is_not_stale(self):
        import getpass
        import socket

        lock = os.path.join(self.root, "lock")
        os.makedirs(lock)
        for pid, error in (("4242", PermissionError), ("9" * 40, None)):
            with open(os.path.join(lock, "owner"), "w") as fh:
                fh.write(
                    "{0} {1} {2}\n".format(socket.gethostname(), pid, getpass.getuser())
                )
            with self.subTest(pid=pid):
                if error is None:
                    self.assertFalse(test_suite.insitu_lock_stale(lock))
                    continue
                with mock.patch.object(test_suite.os, "kill", side_effect=error):
                    self.assertFalse(test_suite.insitu_lock_stale(lock))

    def test_only_this_users_lock_on_this_host_can_be_stale(self):
        import getpass
        import socket

        dead = subprocess.Popen(["true"])
        dead.wait()
        lock = os.path.join(self.root, "lock")
        os.makedirs(lock)
        host, user = socket.gethostname(), getpass.getuser()
        for owner, stale in (
            ((host, dead.pid, user), True),
            (("elsewhere", dead.pid, user), False),
            ((host, dead.pid, "someone"), False),
            ((host, os.getpid(), user), False),
            ((host, "", user), False),
        ):
            with self.subTest(owner=owner):
                with open(os.path.join(lock, "owner"), "w") as fh:
                    fh.write("{0} {1} {2}\n".format(*owner))
                self.assertEqual(test_suite.insitu_lock_stale(lock), stale)

    def test_a_stale_lock_of_this_user_here_does_not_refuse(self):
        import getpass
        import socket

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
        # The configuration's own answer, which is not always its name.
        with mock.patch.object(test_suite, "resolve_baseline_machine") as resolve:
            resolve.return_value = "site-b"
            cmd, _ = test_suite.build_run_command(self.vignette, args)
        self.assertIn("--vignette-arg=--baseline-machine=site-b", cmd)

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


class History(unittest.TestCase):
    """What an in situ record is compared with: runs on the same ranks and
    nodes, and a new backend version is a version comparison."""

    def record(self, seconds, ranks=2, nodes=1, ascent="0.9.6", tool="insitu", **more):
        record = {
            "test_name": "gs01_a",
            "metrics_schema": 10,
            "execution_time": seconds,
            "machine_info": {"paraview_version": None, "visit_version": None},
            "build": {"tool": tool, "ranks": ranks, "nodes": nodes},
        }
        if tool == "insitu":
            record["insitu"] = [
                {"backend": "catalyst", "backend_version": "6.2.1"},
                {"backend": "ascent", "backend_version": ascent},
            ]
        record.update(more)
        return record

    def gate(self, *records):
        import metrics
        import pandas

        with mock.patch("sys.stdout"):
            return metrics.detect_significant_changes(pandas.DataFrame(list(records)))

    def test_the_gate_compares_runs_on_the_same_ranks_and_nodes(self):
        slow = self.gate(self.record(10), self.record(20))
        self.assertIs(slow["Performance_stable"], False)
        self.assertIsNone(self.gate(self.record(10), self.record(20, ranks=4)))
        self.assertIsNone(self.gate(self.record(10), self.record(20, nodes=2)))
        # Past a run on other ranks, to the last one on these.
        slow = self.gate(self.record(10), self.record(5, ranks=4), self.record(20))
        self.assertEqual(slow["previous_value"], 10)

    def test_a_failed_run_does_not_hide_a_regression(self):
        # It has no backend versions, so the next run looked like a new
        # version, which never fails the gate (pre-review).
        failed = self.record(1, insitu=None, run_succeeded=False)
        partly = self.record(1)
        partly["insitu"][0] = {"backend": None, "backend_version": None}
        nameless = self.record(1)
        nameless["insitu"][1]["backend_version"] = None
        for between in (
            failed,
            self.record(1, run_succeeded=False),
            self.record(1, insitu=None),  # no versions recorded
            partly,  # or not every backend's
            nameless,
        ):
            slow = self.gate(self.record(10), between, self.record(20))
            self.assertIs(slow["Performance_stable"], False)
            self.assertEqual(slow["previous_value"], 10)
        self.assertIsNone(self.gate(self.record(10), failed))
        # Nor does --paraview_version stand in for the missing one.
        given = dict(partly, machine_info={"paraview_version": "6.2.1"})
        slow = self.gate(self.record(10), given, self.record(20))
        self.assertEqual(slow["previous_value"], 10)
        self.assertIsNone(self.gate(self.record(10), given))
        # A list that is not one of objects names no version.
        for entries in ([1], [None], ["ascent"]):
            odd = self.record(1, insitu=entries)
            self.assertIsNone(self.gate(self.record(10), odd))
        # Two earlier runs are not compared in the failed one's place.
        self.assertIsNone(self.gate(self.record(10), self.record(20), failed))

    def test_runs_on_other_threads_are_not_compared(self):
        def threads(seconds, count):
            record = self.record(seconds)
            record["build"]["threads"] = count
            return record

        self.assertIsNone(self.gate(threads(10, 8), threads(20, 1)))
        self.assertIsNotNone(self.gate(threads(10, 8), threads(20, 8)))

    def test_a_new_backend_version_is_a_version_comparison(self):
        found = self.gate(self.record(10), self.record(20, ascent="0.9.7"))
        self.assertIs(found["Performance_stable"], True)
        change = found["version_comparison"][0]
        self.assertEqual(change["previous_version"], "ascent 0.9.6, catalyst 6.2.1")
        self.assertEqual(change["current_version"], "ascent 0.9.7, catalyst 6.2.1")

    def test_the_other_suites_are_compared_as_before(self):
        found = self.gate(
            self.record(10, tool="paraview"), self.record(20, ranks=4, tool="paraview")
        )
        self.assertIs(found["Performance_stable"], False)

    def test_drift_keeps_ranks_and_versions_apart(self):
        import drift

        history = {str(i): self.record(10 + i % 2) for i in range(5)}
        for name, last, warned in (
            ("same", self.record(40), True),
            ("ranks", self.record(40, ranks=4), False),
            ("nodes", self.record(40, nodes=2), False),
            ("version", self.record(40, ascent="0.9.7"), False),
        ):
            with self.subTest(last=name):
                found = drift.check_latest(dict(history, zz=last))
                self.assertEqual(bool(found), warned)

    def test_drift_does_not_learn_from_failed_runs(self):
        import drift

        failed = self.record(1000, run_succeeded=False)
        history = {str(i): self.record(10) for i in range(3)}
        history.update({"x{0}".format(i): failed for i in range(9)})
        found = drift.check_latest(dict(history, zz=self.record(40)))
        self.assertEqual(found[0]["median"], 10)

    def test_a_failed_repeat_folds_with_its_own_run(self):
        # It left no backend versions; judged alone it would be the last run.
        import drift

        def repeat(index, **more):
            return self.record(10, run_id="r", repeat={"index": index, "of": 2}, **more)

        folded = drift.collapse_repeats(
            {
                "1": repeat(1, run_succeeded=True),
                "2": repeat(2, run_succeeded=False, insitu=None),
                "3": repeat(1, run_succeeded=True, ranks=4),
            }
        )
        self.assertEqual(len(folded), 2)
        # A killed one could not say its threads either.
        with_threads, without = repeat(1), repeat(2, run_succeeded=False, insitu=None)
        with_threads["build"]["threads"] = 4
        folded = drift.collapse_repeats({"1": with_threads, "2": without})
        self.assertEqual(len(folded), 1)

    def test_the_record_says_how_many_nodes(self):
        args = mock.Mock(test_type="insitu", ranks=4, nodes=2)
        build = test_suite.build_identity({"threads": 3}, args)
        self.assertEqual((build["nodes"], build["threads"]), (2, 3))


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

    def test_a_record_with_a_private_path_is_refused(self):
        import datetime

        import check_submission

        def problems(**fields):
            record = {
                "metrics_schema": 10,
                "run_id": "x",
                "execution_time": 1.0,
                "run_succeeded": True,
            }
            record.update(fields)
            now = datetime.datetime.now()
            return check_submission.check_new_record(
                "site-a", now.strftime("%Y-%m-%d %H:%M:%S"), record, now
            )

        self.assertEqual(
            problems(
                build={"launcher_spec": "srun --cpu-bind=cores"},
                insitu=[{"build_modules": ["paraview/6.2.1"]}],
                rate="3 MB/s and/or n/a, ~5/6 of https://example.org/a/b",
            ),
            [],
        )
        # Slashes in ordinary text, a graphics driver's name among them.
        for text in (
            "NVIDIA RTX PRO 6000 (Blackwell)/PCIe/SSE2",
            "rate (MB)/s/node",
            "[1]/2/3",
            "-O2/-O3/-Os",
            "C#/F#/VB",
        ):
            with self.subTest(text=text):
                self.assertEqual(problems(note=text), [])
        # And a long odd string is answered at once, not in minutes.
        began = time.time()
        self.assertEqual(problems(note="--a" * 20000), [])
        self.assertLess(time.time() - began, 2)
        for fields in (
            {"build": {"launcher_spec": "/home/me/mpi/bin/mpiexec -n 2"}},
            {"note": "-L/apps/me/lib"},
            {"note": "(/apps/me/lib)"},
            {"note": "-isystem/apps/me/include"},
            {"note": "[0]/lustre2/project/me"},
            {"note": "(a)/data1/me"},
            {"note": "(a)C:\\Users\\me"},
            {"note": "--prefixC:\\Users\\me"},
            {"note": "]\\\\server\\me"},
            {"insitu": [{"build_tree": "/home/me/gs/install"}]},
            {"note": "--hostfile=~/hosts"},
            {"note": "C:\\Users\\me\\x"},
            {"note": "file:///home/me/x"},
            {"note": "-L/home/me/lib"},
            {"note": "cc -I~/include"},
            {"note": "~me/x"},
            {"note": "\\\\server\\share"},
            {"note": "`/home/me/x`"},
            {"note": "a|/home/me/x"},
            {"note": "a;/home/me/x"},
            {"note": "me@/home/me/x"},
            {"note": "{/home/me/x}"},
            {"note": "-isystem/home/me/x"},
            {"note": "see (a)/home/me/x"},
            {"note": "a-/home/me/x"},
            {"note": "what?/home/me/x"},
            {"note": "in //home/me/x"},
            {"note": "--prefix/home/me/x"},
            {"note": "-I2/home/me/x"},
            {"note": "$HOME/x"},
            {"note": "a=${HOME}/x"},
            {"note": "+/home/me/x"},
            {"note": "a&/home/me/x"},
            {"note": "%/home/me/x"},
            {"note": "*/home/me/x"},
            {"note": {"/home/me/x": 1}},
        ):
            with self.subTest(fields=fields):
                found = problems(**fields)
                self.assertEqual(len(found), 1, found)
                self.assertIn("path", found[0])

    def test_in_situ_baseline_directory_names_are_checked(self):
        import check_submission

        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo)
        for suite in ("ParaView_Vignettes", "In_Situ_Vignettes"):
            path = os.path.join(
                repo, suite, "x01_a", "Testing", "Baseline", "bad.host.name"
            )
            os.makedirs(path)
            open(os.path.join(path, "x.png"), "w").close()
        self.assertEqual(len(check_submission.baseline_problems(repo)), 2)

    def test_manage_metrics_takes_insitu_on_the_command_line(self):
        import manage_metrics

        args = manage_metrics.build_parser().parse_args(["--test-type", "insitu"])
        self.assertEqual(
            manage_metrics.suite_dir_for(args.test_type), "In_Situ_Vignettes"
        )


if __name__ == "__main__":
    unittest.main()
