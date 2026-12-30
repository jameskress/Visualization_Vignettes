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

import glob
import io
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
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run_tests  # noqa: E402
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
        self.addCleanup(self.remove_reports)
        # The shell's run is not these tests'.
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(test_suite.SUMMARY_RUN_ENV, None)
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

    def remove_reports(self):
        for path in glob.glob(
            os.path.join(HERE, "*_{0}_summary_report*.json".format(self.MACHINE))
        ):
            os.remove(path)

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

    def test_a_call_with_another_spelling_merges_into_the_same_report(self):
        os.environ[test_suite.SUMMARY_RUN_ENV] = "one-run"
        self.assertEqual(self.main("insitu"), 0)
        self.assertEqual(self.main("In_Situ", "--merge-summary"), 0)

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
            # The second comes while run_tests.py waits for the rank.
            "Ctrl-C twice": lambda p: (
                os.killpg(p.pid, signal.SIGINT),
                time.sleep(1),
                os.killpg(p.pid, signal.SIGINT),
            ),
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

    def stop_at_line(self, test_type, stops, line, stdout=None, run=None):
        """Stop run_local_test with the first of `stops`, then with the others
        at the given line (counted from the first stop) of the code that
        handles it and the lines after it. `run` is a shell command that
        prints a line once it can be stopped. Returns whether the line was
        reached and whether the run is left; what the run left to keep the
        stage for is in self.kept."""
        first, later = stops[0], stops[1:]
        started, seen = [], []
        real = subprocess.Popen

        def popen(*args, **kwargs):
            started.append(real(*args, stdout=subprocess.PIPE, **kwargs))
            with started[0].stdout as ready:
                ready.readline()
            return started[0]

        def wait(timeout=None):
            if not seen:
                seen.append(0)
                os.kill(os.getpid(), first)
                time.sleep(5)  # the handler raises here
            return type(started[0]).wait(started[0], timeout)

        def trace(frame, event, _arg):
            if frame.f_code.co_filename != test_suite.__file__:
                return None
            if event == "line" and seen:
                seen[0] += 1
                if 0 <= seen[0] - line < len(later):
                    os.kill(os.getpid(), later[seen[0] - line])
            return trace

        def popen_that_is_stopped(*args, **kwargs):
            process = popen(*args, **kwargs)
            process.wait = wait
            return process

        before = {
            n: signal.getsignal(n)
            for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
        }
        tracing = sys.gettrace()
        args = mock.Mock(test_type=test_type, launcher="none", ranks=1, machine="local")
        try:
            for n in before:
                signal.signal(n, signal.SIG_DFL)
            signal.signal(signal.SIGINT, signal.default_int_handler)
            test_suite.install_stop_handlers()
            with mock.patch.object(
                test_suite.subprocess, "Popen", popen_that_is_stopped
            ), mock.patch.object(
                test_suite,
                "build_run_command",
                lambda *a: (["bash", "-c", run or "echo; exec sleep 60"], __file__),
            ), mock.patch(
                "sys.stdout", io.StringIO()
            ), mock.patch(
                "sys.stderr", io.StringIO()  # SIGHUP replaces both
            ), self.assertRaises(
                (KeyboardInterrupt, SystemExit)
            ):
                if stdout is not None:  # called here: the only reference
                    sys.stdout = stdout()
                sys.settrace(trace)
                try:
                    self.kept = []
                    test_suite.run_local_test(self.vignette, args, keep=self.kept)
                finally:
                    sys.settrace(tracing)
        finally:
            for n, handler in before.items():
                signal.signal(n, handler)
        left = started[0].poll() is None
        if left:
            started[0].kill()
            started[0].wait()
        return seen[0] >= line, left

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_later_stops_at_any_line_leave_nothing_running(self):
        # Two different stops within 0.2 ms: the second was raised before the
        # first had been acted on, and nothing was stopped (independent review
        # of #269 with #267; one in 48 stops of a real suite).
        hup, term, ctrl_c = signal.SIGHUP, signal.SIGTERM, signal.SIGINT
        cases = (
            (ctrl_c, hup),
            (term, ctrl_c),
            (hup, ctrl_c),
            (hup, hup, term),
            (ctrl_c, ctrl_c, ctrl_c),
        )
        for test_type in ("insitu", "ParaView"):
            for stops in cases:
                reached = 0
                for line in range(1, 41):
                    with self.subTest(test_type=test_type, stops=stops, line=line):
                        there, left = self.stop_at_line(test_type, stops, line)
                        reached += there
                        self.assertFalse(left, "the run was left running")
                self.assertGreater(reached, 5)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_only_a_second_ctrl_c_cuts_the_grace_short(self):
        # A closed terminal and Slurm can each stop the suite twice, through
        # the job's shell as well. That is no impatient user: the run still
        # gets its time to end, and its output comes back from the stage.
        hup, term, ctrl_c = signal.SIGHUP, signal.SIGTERM, signal.SIGINT
        slow = "trap 'sleep 0.3; exit' TERM; echo; while :; do sleep 0.05; done"
        for stops, killed in (
            ((hup, hup), False),
            ((hup, term), False),
            ((term, term), False),
            ((ctrl_c, term), False),
            ((ctrl_c, ctrl_c), True),
            ((term, ctrl_c), True),
        ):
            for line in range(3, 8):  # at 2 the first is not counted yet
                with self.subTest(stops=stops, line=line):
                    _, left = self.stop_at_line("ParaView", stops, line, run=slow)
                    self.assertFalse(left)
                    self.assertEqual(bool(self.kept), killed, self.kept)

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "POSIX signals")
    def test_a_stop_while_the_lost_terminal_is_let_go(self):
        # SIGHUP replaces sys.stdout, whose finalizer can run then. What a
        # stop raises in one is discarded, and the first was not raised
        # either: every later stop was ignored, and the run went on.
        class Terminal:
            def write(self, _text):
                pass

            def fileno(self):
                return self.pipe

            def __del__(self):
                came.append(1)
                os.kill(os.getpid(), signal.SIGINT)
                time.sleep(0)  # the handler runs here

        for test_type in ("insitu", "ParaView"):
            with self.subTest(test_type=test_type):
                came = []
                reader, Terminal.pipe = os.pipe()
                self.addCleanup(os.close, reader)
                self.addCleanup(os.close, Terminal.pipe)
                _, left = self.stop_at_line(test_type, (signal.SIGHUP,), 1, Terminal)
                self.assertEqual(came, [1])
                self.assertFalse(left)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_second_ctrl_c_ends_the_wait_except_in_situ(self):
        # What a run leaves can outlast even SIGKILL (stuck in I/O). An in
        # situ run's ranks need run_tests.py's stop, so there it waits.
        for test_type, waits in (("ParaView", False), ("insitu", True)):
            with self.subTest(test_type=test_type), mock.patch.object(
                test_suite, "_only_zombies", return_value=False
            ), mock.patch.object(
                test_suite, "_signal_group"
            ) as sent, mock.patch.object(
                test_suite, "STOP_GRACE", 1
            ), mock.patch.object(
                test_suite, "KILL_WAIT", 2
            ):
                began = time.time()
                self.stop_at_line(test_type, (signal.SIGINT, signal.SIGINT), 5)
                self.assertEqual(time.time() - began > 1.5, waits)
                self.assertIn(signal.SIGKILL, [c[0][1] for c in sent.call_args_list])

    def test_a_stop_as_the_handlers_go_leaves_them_working(self):
        saved = signal.getsignal(signal.SIGINT)
        self.addCleanup(signal.signal, signal.SIGINT, saved)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        with test_suite._one_stop_raises() as stops:
            ours = signal.getsignal(signal.SIGINT)
            stops.append(signal.SIGINT)
            ours(signal.SIGINT, None)  # counted only
        with self.assertRaises(KeyboardInterrupt):
            ours(signal.SIGINT, None)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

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
        # Nothing measured it, so it adds no record (#267).
        self.assertEqual(self.main(), 0)
        before = self.records()
        kill = "#!/bin/bash\nkill -{0} $PPID\nsleep 1\n"
        for sig in ("KILL", "TERM"):
            with self.subTest(sig=sig):
                with open(os.path.join(self.vignette, "run_local.sh"), "w") as fh:
                    fh.write(kill.format(sig))
                self.assertNotEqual(self.main(), 0)
                self.assertEqual(self.records(), before)
                with open(
                    os.path.join(self.vignette, "Testing", "run_result.json")
                ) as fh:
                    result = json.load(fh)
                self.assertIs(result["succeeded"], False)
                self.assertIn("without writing", result["suite_error"])

    def test_a_killed_run_is_not_judged_by_the_runs_before_it(self):
        # It appended no record, and the gate compared the two before it: a
        # regression reported for a run that measured nothing.
        self.assertEqual((self.main(), self.main()), (0, 0))
        history = os.path.join(
            self.vignette,
            "Testing",
            "performance_metrics_{0}.json".format(self.MACHINE),
        )
        with open(history) as fh:
            records = json.load(fh)
        for stamp, seconds in zip(sorted(records), (1.0, 50.0)):
            records[stamp]["execution_time"] = seconds
        with open(history, "w") as fh:
            json.dump(records, fh)
        test_suite.APPENDED_HISTORIES.clear()  # as in a call of its own
        with open(os.path.join(self.vignette, "run_local.sh"), "w") as fh:
            fh.write("#!/bin/bash\nkill -KILL $PPID\nsleep 1\n")
        self.assertNotEqual(self.main(), 0)
        with open(self.report) as fh:
            report = json.load(fh)
        self.assertEqual(report["significant_performance_changes"], [])
        self.assertTrue(report["any_tests_failed"])

    def test_a_nonzero_exit_outranks_a_result_that_says_passed(self):
        # run_tests.py crashed after it wrote that the run had passed.
        with open(os.path.join(self.vignette, "Testing", "run_result.json"), "w") as fh:
            json.dump({"succeeded": True, "returncode": 0, "skipped": True}, fh)
        result = test_suite._runners_verdict(
            os.path.join(self.vignette, "Testing"), 1, None
        )
        self.assertIs(result["succeeded"], False)
        self.assertIn("exited 1", result["suite_error"])
        self.assertTrue(
            test_suite.check_failure(os.path.join(self.vignette, "Testing"), False)
        )

    def test_no_stage_for_the_in_situ_suite(self):
        with mock.patch("sys.stderr") as err, self.assertRaises(SystemExit) as stop:
            self.main("insitu", "--stage-dir", self.root)
        self.assertEqual(stop.exception.code, 2)
        said = "".join(str(c.args[0]) for c in err.write.call_args_list)
        self.assertIn("not supported for the in situ suite", said)

    def test_the_suite_outwaits_the_stop_of_the_ranks(self):
        # Killed before it has stopped them, run_tests.py leaves them running.
        self.assertGreaterEqual(test_suite.STOP_GRACE, run_tests.GROUP_STOP_GRACE + 5)

    def test_the_launcher_s_word_is_asked_for_every_in_situ_run(self):
        args = mock.Mock(test_type="insitu", launcher="none", ranks=1, machine="local")
        self.assertTrue(test_suite.ranks_outside_group(args))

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

    def test_bless_and_submit_are_refused(self):
        for flag in ("--bless", "--submit"):
            with self.subTest(flag=flag):
                self.assertEqual(self.main("insitu", flag), 2)

    def test_another_sweeps_output_is_neither_cleared_nor_read(self):
        # The suite cleared output/ after looking for the lock, so a sweep
        # that started in between lost its lock and its runs (fifth review of
        # #269). Only run_local.sh, whose lock it is, replaces anything there.
        self.assertEqual(self.main(), 0)  # what "their" sweep is writing
        shutil.copy(
            os.path.join(
                REPO, "In_Situ_Vignettes", "gs01_firstInSituImage", "run_local.sh"
            ),
            os.path.join(self.vignette, "run_local.sh"),
        )
        lock = os.path.join(self.vignette, "output", ".run_local.lock")
        os.makedirs(lock)
        with open(os.path.join(lock, "owner"), "w") as fh:
            fh.write("elsewhere 4242 them\n")
        keep = os.path.join(self.vignette, "output", "runs", "theirs")
        os.makedirs(keep)
        results = os.path.join(self.vignette, "output", "np2", "gs99_demo_results.json")
        now = time.time()
        # Written just now, or an hour ago: neither is this run's.
        for written in (now + 60, now - 3600):
            with self.subTest(written=written - now):
                os.utime(results, (written, written))
                self.assertNotEqual(self.main(), 0)
                self.assertTrue(os.path.isdir(keep))
                self.assertTrue(os.path.isfile(os.path.join(lock, "owner")))
                last = self.records()[-1]
                self.assertIs(last["run_succeeded"], False)
                self.assertEqual(last["insitu"], [])
                with open(
                    os.path.join(self.vignette, "Testing", "run_result.json")
                ) as fh:
                    result = json.load(fh)
                self.assertEqual(result["verdict_source"], "not run")
                self.assertIn("is in use by another", result["error"])
                # The reason names the lock's owner and is not published.
                self.assertNotIn("in use by", json.dumps(last))

    def test_the_other_suites_still_start_from_an_empty_output(self):
        for test_type, cleared in (("ParaView", True), ("insitu", False)):
            args = mock.Mock(
                test_type=test_type,
                submit=False,
                generate_metrics=False,
                bless=False,
                stage_dir=None,
            )
            with self.subTest(test_type=test_type), mock.patch.object(
                test_suite, "clear_output_directory", return_value=None
            ) as clear, mock.patch.object(
                test_suite, "run_local_test", side_effect=KeyboardInterrupt
            ), mock.patch(
                "sys.stdout"
            ), self.assertRaises(
                KeyboardInterrupt
            ):
                test_suite.run_test(self.vignette, "gs99_demo", args)
            self.assertEqual(clear.called, cleared)

    def test_a_result_corrected_to_failed_fails_the_suite(self):
        # The correction was only in the dictionary returned; check_failure
        # and the summary read the file, which still said passed or skipped
        # (fifth review of #269).
        real = test_suite.build_run_command

        def then_fail(*args):
            cmd, path = real(*args)
            return ["bash", "-c", '"$@"; exit 1', "x"] + cmd, path

        for status in ("ok", "skipped"):
            with self.subTest(status=status), mock.patch.dict(
                os.environ, FAKE_STATUS=status
            ), mock.patch.object(test_suite, "build_run_command", then_fail):
                self.assertNotEqual(self.main(), 0)
                with open(self.report) as fh:
                    self.assertTrue(json.load(fh)["any_tests_failed"])

    def test_the_gate_judges_the_run_it_reports(self):
        # It judged the newest record, which another invocation can have
        # appended since, on other ranks (fifth review of #269).
        def seen_with(later):
            judged = []

            def detect(frame):
                judged.append([r["build"]["ranks"] for r in frame.to_dict("records")])

            real = test_suite.log_performance

            def log(*args, **kwargs):
                real(*args, **kwargs)
                path = os.path.join(
                    self.vignette,
                    "Testing",
                    "performance_metrics_{0}.json".format(self.MACHINE),
                )
                with open(path) as fh:
                    history = json.load(fh)
                theirs = json.loads(json.dumps(history[max(history)]))
                theirs["build"]["ranks"] = 64
                if later:
                    history["9999-01-01T00:00:00"] = theirs
                with open(path, "w") as fh:
                    json.dump(history, fh)

            with mock.patch.object(
                test_suite, "detect_significant_changes", detect
            ), mock.patch.object(test_suite, "log_performance", log):
                self.assertEqual(self.main(), 0)
            return judged[0]

        self.assertEqual(seen_with(False)[-1], 2)
        self.assertEqual(seen_with(True)[-1], 2)

    def test_a_record_does_not_name_its_host(self):
        import datetime

        import check_submission

        self.assertEqual(self.main(), 0)
        record = self.records()[-1]
        self.assertIsNone(record["machine_info"]["node"])

        def problems(config, node, tool="insitu"):
            changed = json.loads(json.dumps(record))
            changed["machine_info"]["node"] = node
            changed["build"]["tool"] = tool
            return check_submission.check_new_record(
                config, "2026-12-01T00:00:00", changed, datetime.datetime.now()
            )

        self.assertEqual(problems("site-a", None), [])
        self.assertIn("host name", problems("site-a", "cn01.example.org")[0])
        # Recorded without --machine_name, or under a published host's name.
        self.assertIn("--machine_name", problems("cn01", "cn01.example.org")[0])
        listed = sorted(check_submission.PUBLIC_NAMES)[0]
        self.assertEqual(problems(listed, listed), [])
        # The other suites' records have always had it.
        self.assertEqual(problems("site-a", "cn01.example.org", "paraview"), [])

    def test_a_history_named_by_its_host_keeps_the_host(self):
        # Or check_submission.py could not tell that it is one.
        uname = mock.Mock(node="CN01.example.org")
        for config, kept in ((None, True), ("cn01", True), ("site-a", False)):
            with self.subTest(config=config), mock.patch.object(
                test_suite.platform, "uname", return_value=uname
            ), mock.patch.object(
                test_suite, "host_hardware", return_value={}
            ), mock.patch.object(
                test_suite.json, "dump"
            ) as dump:
                test_suite.log_performance(
                    "gs99_demo", {"build": {"tool": "insitu"}}, self.vignette, config
                )
                (record,) = dump.call_args[0][0].values()
                self.assertEqual(
                    record["machine_info"]["node"], uname.node if kept else None
                )

    def test_python_e_reaches_the_child(self):
        # `python -E test_suite.py` is for a shell whose PYTHONPATH belongs to
        # ParaView's Python; run_tests.py starts in the same shell (#311).
        library = os.path.join(self.root, "library")
        os.makedirs(library)
        with open(os.path.join(library, "json.py"), "w") as handle:
            handle.write('raise AssertionError("SRE module mismatch")\n')
        code = (
            "import subprocess, sys\n"
            "sys.path.insert(0, sys.argv.pop(1))\n"
            "import test_suite\n"
            "args = test_suite.build_parser().parse_args("
            "['.', '--test_type', 'insitu', '--machine_name', 'site-a'])\n"
            "cmd, script = test_suite.build_run_command('gs99_demo', args)\n"
            "at = cmd.index(script)\n"
            "sys.exit(subprocess.call(cmd[:at + 1] + ['--help']))\n"
        )
        # The child is the first `python` on PATH: this one, by a script, as a
        # link to a venv's Python can lose its packages.
        python = os.path.join(library, "python")
        with open(python, "w") as handle:
            handle.write('#!/bin/sh\nexec "{0}" "$@"\n'.format(sys.executable))
        os.chmod(python, 0o755)
        path = library + os.pathsep + os.environ["PATH"]
        env = dict(os.environ, PYTHONPATH=library, PATH=path)
        proc = subprocess.run(
            [sys.executable, "-E", "-c", code, HERE],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        # Without -E, PYTHONPATH is the caller's choice and stays in force.
        cmd, script = test_suite.build_run_command(
            self.vignette,
            test_suite.build_parser().parse_args(
                [self.root, "--test_type", "insitu", "--machine_name", "site-a"]
            ),
        )
        options = ["-E"] if sys.flags.ignore_environment else []
        self.assertEqual(cmd[1 : cmd.index(script)], options)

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
            "metrics_schema": 11,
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

    def test_drift_does_not_judge_a_run_the_gate_skips(self):
        # A failed run's time is its crash's (CodeRabbit on #269).
        import drift

        history = {str(i): self.record(10) for i in range(5)}
        nameless = self.record(1000)
        nameless["insitu"][1]["backend_version"] = None
        for name, last in (
            ("failed", self.record(1000, run_succeeded=False)),
            ("no versions", self.record(1000, insitu=None)),
            ("one without a version", nameless),
        ):
            with self.subTest(last=name):
                # Nor against others like it.
                alike = {"y{0}".format(i): dict(last, execution_time=10) for i in "abc"}
                everything = dict(history, zz=last, **alike)
                self.assertEqual(drift.check_latest(everything), [])
                self.assertEqual(drift.check_history(everything.items())["zz"], [])
                self.assertIsNone(self.gate(*history.values(), last))
        # The other suites are judged as before.
        other = {k: self.record(10, tool="paraview") for k in "abc"}
        other["zz"] = self.record(40, tool="paraview", run_succeeded=False)
        self.assertEqual(len(drift.check_latest(other)), 1)

    def repeats(self, *runs):
        """A history of one --run-id: (index, seconds, Ascent version), no
        version for a repeat that failed before it could name one."""
        history = {}
        for number, (index, seconds, version) in enumerate(runs):
            repeat = {"run_id": "r", "repeat": {"index": index, "of": 2}}
            if version is None:
                repeat.update(insitu=None, run_succeeded=False)
            history["t{0}".format(number)] = self.record(
                seconds, ascent=version, **repeat
            )
        return history

    def test_backend_versions_in_one_run_id_fold_separately(self):
        # One explicit --run-id for two builds (CodeRabbit on #269).
        import drift

        a, b = "0.9.6", "0.9.7"
        for name, runs, expected in (
            (
                "two versions",
                ((1, 10, a), (2, 12, a), (1, 40, b), (2, 42, b)),
                {"t1": (11, True), "t3": (41, True)},
            ),
            (
                "the first run's last repeat failed",
                ((1, 10, a), (2, 1, None), (1, 40, b), (2, 42, b)),
                {"t1": (10, False), "t3": (41, True)},
            ),
            (
                "the second run's first repeat failed",
                ((1, 10, a), (2, 12, a), (1, 1, None), (2, 42, b)),
                {"t1": (11, True), "t3": (42, False)},
            ),
            (
                "every repeat of the second run failed",
                ((1, 10, a), (2, 12, a), (1, 1, None), (2, 3, None)),
                {"t1": (11, True), "t3": (2, False)},
            ),
            (
                "the first run stopped after one repeat",
                ((1, 10, a), (1, 1, None), (2, 42, b)),
                {"t0": (10, True), "t2": (42, False)},
            ),
        ):
            with self.subTest(name):
                history = self.repeats(*runs)
                folded = drift.collapse_repeats(history)
                self.assertEqual(
                    {
                        t: (r["execution_time"], r["run_succeeded"])
                        for t, r in folded.items()
                    },
                    expected,
                )

    def test_each_repeat_has_the_drift_verdict_of_its_own_version(self):
        import drift

        a, b = "0.9.6", "0.9.7"
        history = {
            "e{0}{1}".format(version, i): self.record(10, ascent=version)
            for version in (a, b)
            for i in range(4)
        }
        history.update(self.repeats((1, 40, a), (2, 40, a), (1, 10, b), (2, 10, b)))
        verdicts = drift.check_history(history.items())
        self.assertEqual(sorted(verdicts), sorted(history))
        self.assertEqual(
            [verdicts["t{0}".format(i)][0]["verdict"] for i in range(4)],
            ["drift", "drift", "ok", "ok"],
        )

    def test_a_failed_repeat_with_some_versions_folds_with_its_own_run(self):
        # Ascent ran and Catalyst never started: one version of the two.
        import drift

        history = self.repeats((1, 10, "0.9.6"), (2, 1, "0.9.6"))
        history["t1"]["insitu"] = history["t1"]["insitu"][1:]
        history["t1"]["run_succeeded"] = False
        folded = drift.collapse_repeats(history)
        self.assertEqual(list(folded), ["t1"])
        self.assertEqual(folded["t1"]["execution_time"], 10)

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

    def test_repeats_on_other_threads_are_another_run(self):
        # One --run-id given twice, with --threads 1 and 4 (fifth review).
        import drift

        history = {}
        for index, (threads, seconds) in enumerate(
            ((1, 10), (1, 10), (4, 40), (4, 40))
        ):
            record = self.record(seconds, run_id="r", repeat={"index": 1, "of": 2})
            record["build"]["threads"] = threads
            history[str(index)] = record
        folded = drift.collapse_repeats(history)
        self.assertEqual(
            [(r["build"]["threads"], r["execution_time"]) for r in folded.values()],
            [(1, 10), (4, 40)],
        )

    def test_a_killed_run_records_the_threads_it_was_given(self):
        # It leaves no result to say, and must fold with its own repeats.
        def threads(asked, result=None):
            args = mock.Mock(test_type="insitu", ranks=4, nodes=1, threads=asked)
            return test_suite.build_identity(result, args)["threads"]

        with mock.patch.dict(os.environ):
            os.environ.pop("SLURM_CPUS_PER_TASK", None)
            self.assertEqual(threads(None), 1)
            self.assertEqual(threads(4), 4)
            os.environ["SLURM_CPUS_PER_TASK"] = "8"
            self.assertEqual(threads(None), 8)
            self.assertEqual(threads(4), 4)
            self.assertEqual(threads(None, {"threads": 2}), 2)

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
                "metrics_schema": 11,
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
