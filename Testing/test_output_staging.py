#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_output_staging.py -- a vignette runs from a copy on node-local storage
# while it is timed (--stage-dir)
#
# Shaheen's /scratch was slow to write on 7 and 8 Dec 2026 (600-1150 ms per
# write before vignettes), so most records were held. James chose (9 Dec) to
# keep writing to the shared file system out of the timing. Each vignette
# runs from a copy of its directory on the stage, beside links to the rest
# of the checkout, and what it wrote is copied back afterwards; the
# checkout is not changed during the run (re-review of #267, 14 Dec 2026,
# replacing a design that linked output/ into the stage).
#
# Author: James Kress, <james@jameskress.com>

import os
import platform
import shutil
import signal
import subprocess
import argparse
import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_suite  # noqa: E402


_real_killpg = getattr(os, "killpg", None)


def _guarded_killpg(pgid, signum):
    """No test in this file may signal anything but a child's group:
    killpg(1) is every process of the user (28 Dec 2026)."""
    if pgid <= 1 or pgid == os.getpgrp():
        raise AssertionError("a test tried os.killpg({0}, {1})".format(pgid, signum))
    return _real_killpg(pgid, signum)


def setUpModule():
    if _real_killpg is not None:
        os.killpg = _guarded_killpg


def tearDownModule():
    if _real_killpg is not None:
        os.killpg = _real_killpg


def stop_handlers(test):
    """The suite's stop handlers, with every signal they touch put back after
    the test: one left ignored is inherited by a later test's children."""
    import signal

    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        if hasattr(signal, name):
            number = getattr(signal, name)
            test.addCleanup(signal.signal, number, signal.getsignal(number))
    test_suite.install_stop_handlers()


class StagingBase(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.repo = os.path.join(self.root, "repo")
        self.vignette = os.path.join(self.repo, "ParaView_Vignettes", "ex99_demo")
        for path in (
            os.path.join(self.vignette, "Testing", "Baseline"),
            os.path.join(self.vignette, "output"),
            os.path.join(self.repo, "ParaView_Vignettes", "ex98_other"),
            os.path.join(self.repo, "data"),
            os.path.join(self.repo, "Testing"),
            os.path.join(self.repo, ".git"),
        ):
            os.makedirs(path)
        self.write(os.path.join(self.vignette, "ex99_demo.py"), "print('hi')")
        self.write(os.path.join(self.vignette, "Testing", "Baseline", "a.png"), "base")
        self.write(os.path.join(self.vignette, "output", "old.png"), "old")
        self.write(os.path.join(self.vignette, "ex99_demo.mp4"), "old movie")
        self.write(os.path.join(self.repo, "data", "noise.silo"), "data")
        self.stage = os.path.join(self.root, "node-tmp")

    @staticmethod
    def write(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def runs(self):
        """The run directories now on the stage."""
        if not os.path.isdir(self.stage):
            return []
        return [
            n for n in os.listdir(self.stage) if n.startswith(test_suite.STAGE_PREFIX)
        ]

    def checkout_files(self):
        out = {}
        for root, _, names in os.walk(self.vignette):
            for name in names:
                path = os.path.join(root, name)
                out[os.path.relpath(path, self.vignette)] = open(path).read()
        return out


class StageCopy(StagingBase):
    def test_the_run_directory_is_a_copy_beside_links_to_the_checkout(self):
        run_dir, _ = test_suite.stage_copy(self.vignette, self.stage)
        self.assertTrue(
            run_dir.endswith(os.path.join("ParaView_Vignettes", "ex99_demo"))
        )
        self.assertFalse(os.path.islink(run_dir))
        self.assertTrue(os.path.isfile(os.path.join(run_dir, "ex99_demo.py")))
        self.assertTrue(
            os.path.isfile(os.path.join(run_dir, "Testing", "Baseline", "a.png"))
        )
        # The run makes its own output/; old movies are not copied.
        self.assertFalse(os.path.exists(os.path.join(run_dir, "output")))
        self.assertFalse(os.path.exists(os.path.join(run_dir, "ex99_demo.mp4")))
        # A frozen vignette reads script_dir/../../data: the checkout's.
        data = os.path.join(run_dir, "..", "..", "data", "noise.silo")
        self.assertEqual(
            os.path.realpath(data), os.path.join(self.repo, "data", "noise.silo")
        )
        stage = os.path.dirname(os.path.dirname(run_dir))
        self.assertTrue(os.path.islink(os.path.join(stage, "Testing")))
        self.assertTrue(
            os.path.islink(os.path.join(stage, "ParaView_Vignettes", "ex98_other"))
        )
        self.assertFalse(os.path.lexists(os.path.join(stage, ".git")))

    def test_each_run_has_its_own_directory(self):
        # Two checkouts with one --stage-dir never share or delete a stage
        # (CodeRabbit on #267).
        first, _ = test_suite.stage_copy(self.vignette, self.stage)
        second, _ = test_suite.stage_copy(self.vignette, self.stage)
        self.assertNotEqual(first, second)
        self.assertTrue(os.path.isdir(first))
        self.assertEqual(len(self.runs()), 2)

    def test_the_checkout_is_not_changed_during_the_run(self):
        before = self.checkout_files()
        run_dir, _ = test_suite.stage_copy(self.vignette, self.stage)
        self.write(os.path.join(run_dir, "output", "f1.png"), "new")
        self.write(os.path.join(run_dir, "Testing", "output.log"), "log")
        self.assertEqual(self.checkout_files(), before)

    def test_new_and_changed_files_are_copied_back_and_the_stage_removed(self):
        os.remove(
            os.path.join(self.vignette, "output", "old.png")
        )  # cleared by the suite
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        self.write(os.path.join(run_dir, "output", "frames", "f1.png"), "frame")
        os.makedirs(os.path.join(run_dir, "output", "empty"))
        self.write(os.path.join(run_dir, "ex99_demo.mp4"), "new movie")
        self.write(os.path.join(run_dir, "Testing", "output.log"), "log")
        copies = []
        real = shutil.copy2
        with mock.patch.object(
            test_suite.shutil,
            "copy2",
            side_effect=lambda *a, **k: copies.append(a[0]) or real(*a, **k),
        ):
            self.assertEqual(test_suite.copy_back(run_dir, self.vignette, snapshot), [])
        self.assertEqual(len(copies), 3)  # not the script or the baseline
        files = self.checkout_files()
        self.assertEqual(files[os.path.join("output", "frames", "f1.png")], "frame")
        self.assertEqual(files["ex99_demo.mp4"], "new movie")
        self.assertEqual(files[os.path.join("Testing", "output.log")], "log")
        self.assertTrue(os.path.isdir(os.path.join(self.vignette, "output", "empty")))
        self.assertEqual(self.runs(), [])

    def test_a_failed_copy_keeps_the_stage_and_does_not_raise(self):
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        for i in range(3):
            self.write(os.path.join(run_dir, "output", "f{0}.png".format(i)), str(i))
        real, calls = shutil.copy2, []

        def copy(src, dst, **kw):
            calls.append(src)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real(src, dst, **kw)

        with mock.patch.object(
            test_suite.shutil, "copy2", side_effect=copy
        ), mock.patch("sys.stdout"):
            problems = test_suite.copy_back(run_dir, self.vignette, snapshot)
        self.assertEqual(len(problems), 1)
        self.assertIn("No space left", problems[0])
        self.assertTrue(os.path.isdir(run_dir))  # every frame is still there
        self.assertEqual(len(os.listdir(os.path.join(run_dir, "output"))), 3)
        leftovers = [
            n
            for n in os.listdir(os.path.join(self.vignette, "output"))
            if n.endswith(test_suite.COPY_SUFFIX)
        ]
        self.assertEqual(leftovers, [])

    def test_links_the_run_made_are_copied_back_as_links(self):
        # /code-review of #267: os.walk lists a link to a directory among the
        # directories, so output/latest -> run_001 was lost with the stage.
        shutil.rmtree(os.path.join(self.vignette, "output"))
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        out = os.path.join(run_dir, "output")
        self.write(os.path.join(out, "run_001", "f.png"), "frame")
        os.symlink("run_001", os.path.join(out, "latest"))
        # An absolute path into the stage would dangle once it is removed.
        os.symlink(os.path.join(out, "run_001"), os.path.join(out, "absolute"))
        os.symlink(os.path.join(out, "run_001", "f.png"), os.path.join(out, "last.png"))
        os.symlink("nowhere", os.path.join(out, "dangling"))
        data = os.path.join(os.path.dirname(os.path.dirname(run_dir)), "data")
        os.symlink(data, os.path.join(out, "data"))
        self.assertEqual(test_suite.copy_back(run_dir, self.vignette, snapshot), [])
        self.assertEqual(self.runs(), [])
        back = os.path.join(self.vignette, "output")
        self.assertEqual(os.readlink(os.path.join(back, "latest")), "run_001")
        self.assertEqual(os.readlink(os.path.join(back, "dangling")), "nowhere")
        for name in ("latest/f.png", "absolute/f.png", "last.png"):
            with open(os.path.join(back, name)) as handle:
                self.assertEqual(handle.read(), "frame", name)
        self.assertTrue(os.path.isfile(os.path.join(back, "data", "noise.silo")))

    def test_an_absolute_link_is_moved_only_when_it_points_into_the_stage(self):
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        stage = os.path.dirname(os.path.dirname(run_dir))
        out = os.path.join(run_dir, "output")
        os.makedirs(out)
        other = stage + "-other"
        os.symlink(os.path.join(other, "x"), os.path.join(out, "beside"))
        os.symlink(
            os.path.join(stage, "..", "..", "elsewhere"), os.path.join(out, "climbs")
        )
        # `current` may be a link: then this is not <root>/app/lib.
        through = os.path.join(self.root, "app", "current", "..", "lib")
        os.symlink(through, os.path.join(out, "through"))
        self.assertEqual(test_suite.copy_back(run_dir, self.vignette, snapshot), [])
        back = os.path.join(self.vignette, "output")
        self.assertEqual(
            os.readlink(os.path.join(back, "beside")), os.path.join(other, "x")
        )
        self.assertEqual(os.readlink(os.path.join(back, "through")), through)
        self.assertEqual(
            os.readlink(os.path.join(back, "climbs")),
            os.path.join(self.root, "elsewhere"),
        )

    def test_dotdot_after_a_link_keeps_its_meaning(self):
        # CodeRabbit on #267: "current/.." is where `current` points, one up.
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        out = os.path.join(run_dir, "output")
        outside = os.path.join(self.root, "external")
        self.write(os.path.join(outside, "payload"), "external")
        os.makedirs(os.path.join(outside, "version"))
        self.write(os.path.join(out, "run_001", "f.png"), "frame")
        os.symlink(os.path.join(outside, "version"), os.path.join(out, "current"))
        os.symlink("run_001", os.path.join(out, "latest"))
        for name, target in (
            ("away", ("current", "..", "payload")),
            ("inside", ("latest", "..", "run_001", "f.png")),
            ("plain", ("latest", "f.png")),
        ):
            os.symlink(os.path.join(out, *target), os.path.join(out, name))
        self.assertEqual(test_suite.copy_back(run_dir, self.vignette, snapshot), [])
        self.assertEqual(self.runs(), [])
        back = os.path.join(self.vignette, "output")
        for name, text in (
            ("away", "external"),
            ("inside", "frame"),
            ("plain", "frame"),
        ):
            with open(os.path.join(back, name)) as handle:
                self.assertEqual(handle.read(), text, name)
        # A link on the way, with no ".." after it, is still followed.
        self.assertEqual(
            os.readlink(os.path.join(back, "plain")),
            os.path.join(back, "latest", "f.png"),
        )

    def test_a_stage_reached_through_a_link_is_still_the_stage(self):
        real = os.path.join(self.root, "real-stage")
        os.makedirs(real, 0o700)
        linked = os.path.join(self.root, "linked-stage")
        os.symlink(real, linked)
        run_dir, snapshot = test_suite.stage_copy(self.vignette, real)
        # stage_copy resolves the stage: name it the other way here.
        run_dir = run_dir.replace(real, linked, 1)
        out = os.path.join(run_dir, "output")
        self.write(os.path.join(out, "run_001", "f.png"), "frame")
        os.symlink(
            os.path.join(out, "run_001", "..", "run_001", "f.png"),
            os.path.join(out, "last.png"),
        )
        self.assertEqual(test_suite.copy_back(run_dir, self.vignette, snapshot), [])
        with open(os.path.join(self.vignette, "output", "last.png")) as handle:
            self.assertEqual(handle.read(), "frame")

    def test_a_directory_is_never_written_through_a_link_of_the_checkout(self):
        os.symlink("Baseline", os.path.join(self.vignette, "Testing", "shared"))
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        shared = os.path.join(run_dir, "Testing", "shared")
        os.remove(shared)
        self.write(os.path.join(shared, "a.png"), "not the baseline")
        with mock.patch("sys.stdout"):
            problems = test_suite.copy_back(run_dir, self.vignette, snapshot)
        self.assertEqual(len(problems), 1)
        self.assertIn(os.path.join("Testing", "shared"), problems[0])
        self.assertEqual(len(self.runs()), 1)
        baseline = os.path.join(self.vignette, "Testing", "Baseline", "a.png")
        with open(baseline) as handle:
            self.assertEqual(handle.read(), "base")

    def test_a_link_that_was_there_before_the_run_is_left_alone(self):
        kept = os.path.join(self.vignette, "Testing", "shared")
        os.symlink("Baseline", kept)
        before = os.lstat(kept).st_ino
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        self.assertIn(os.path.join("Testing", "shared"), snapshot)
        self.assertEqual(test_suite.copy_back(run_dir, self.vignette, snapshot), [])
        self.assertEqual(os.lstat(kept).st_ino, before)

    def test_a_link_that_cannot_replace_a_directory_keeps_the_stage(self):
        # output/latest is a directory in the checkout: say so, lose nothing.
        self.write(os.path.join(self.vignette, "output", "latest", "f.png"), "old")
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        os.makedirs(os.path.join(run_dir, "output", "run_001"))
        os.symlink("run_001", os.path.join(run_dir, "output", "latest"))
        with mock.patch("sys.stdout"):
            problems = test_suite.copy_back(run_dir, self.vignette, snapshot)
        self.assertEqual(len(problems), 1)
        self.assertIn("latest", problems[0])
        self.assertEqual(len(self.runs()), 1)
        self.assertEqual(
            sorted(os.listdir(os.path.join(self.vignette, "output"))),
            ["latest", "old.png", "run_001"],
        )

    def test_a_hand_made_output_link_is_followed_as_before(self):
        # CodeRabbit on #267: output/ pointed at a bigger disk by hand is not
        # a staging link, and the vignette runs.
        bigger = os.path.join(
            self.root, "bigger", "ParaView_Vignettes", "ex99_demo", "output"
        )
        os.makedirs(bigger)
        shutil.rmtree(os.path.join(self.vignette, "output"))
        os.symlink(bigger, os.path.join(self.vignette, "output"))
        args = mock.Mock(stage_dir=self.stage)
        with test_suite.staged_run(self.vignette, args, []) as run_dir:
            self.write(os.path.join(run_dir, "output", "f.png"), "frame")
        self.assertEqual(os.listdir(bigger), ["f.png"])


class StagedRun(StagingBase):
    def test_copied_back_even_when_the_run_raises(self):
        args = mock.Mock(stage_dir=self.stage)
        with self.assertRaises(RuntimeError):
            with test_suite.staged_run(self.vignette, args, []) as run_dir:
                self.write(os.path.join(run_dir, "output", "partial.png"), "x")
                raise RuntimeError("runner crashed")
        self.assertTrue(
            os.path.isfile(os.path.join(self.vignette, "output", "partial.png"))
        )
        self.assertEqual(self.runs(), [])

    def test_sigterm_copies_back(self):
        import signal

        stop_handlers(self)
        args = mock.Mock(stage_dir=self.stage)
        with self.assertRaises(SystemExit) as caught:
            with test_suite.staged_run(self.vignette, args, []) as run_dir:
                self.write(os.path.join(run_dir, "output", "f0.png"), "0")
                os.kill(os.getpid(), signal.SIGTERM)
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)
        self.assertTrue(os.path.isfile(os.path.join(self.vignette, "output", "f0.png")))

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX signals")
    def test_a_first_sigterm_during_the_copy_back_waits_for_it(self):
        # Pre-review of #267: a stop mid copy back left part of the files
        # and a .vv-copy in the checkout.
        import signal

        stop_handlers(self)
        real, calls = shutil.copy2, []

        def copy2(*a, **k):
            calls.append(a)
            if len(calls) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
            return real(*a, **k)

        args = mock.Mock(stage_dir=self.stage)
        with mock.patch.object(test_suite.shutil, "copy2", copy2):
            with self.assertRaises(SystemExit), mock.patch("sys.stdout"):
                with test_suite.staged_run(self.vignette, args, []) as run_dir:
                    for i in range(5):
                        self.write(
                            os.path.join(run_dir, "output", "f{0}".format(i)), "x"
                        )
        out = os.listdir(os.path.join(self.vignette, "output"))
        for i in range(5):
            self.assertIn("f{0}".format(i), out)
        self.assertFalse([n for n in out if n.endswith(test_suite.COPY_SUFFIX)])
        self.assertEqual(self.runs(), [])

    def test_a_second_sigterm_does_not_cut_the_copy_back(self):
        # /code-review of #267: Slurm and run_suite each send one.
        import signal

        stop_handlers(self)
        real = test_suite.copy_back

        def copy_back(*a):
            os.kill(os.getpid(), signal.SIGTERM)  # arrives mid copy back
            return real(*a)

        args = mock.Mock(stage_dir=self.stage)
        with mock.patch.object(test_suite, "copy_back", copy_back):
            with self.assertRaises(SystemExit):
                with test_suite.staged_run(self.vignette, args, []) as run_dir:
                    self.write(os.path.join(run_dir, "output", "f0.png"), "0")
                    os.kill(os.getpid(), signal.SIGTERM)
        self.assertTrue(os.path.isfile(os.path.join(self.vignette, "output", "f0.png")))
        self.assertEqual(self.runs(), [])

    def test_a_setup_failure_changes_nothing_and_says_why(self):
        # CodeRabbit on #267: a failed setup fails the vignette, not the
        # suite, and leaves nothing half made.
        before = self.checkout_files()
        args, problems = mock.Mock(stage_dir=self.stage), []
        with mock.patch.object(
            test_suite.shutil,
            "copytree",
            side_effect=OSError(28, "No space left on device"),
        ):
            with test_suite.staged_run(self.vignette, args, problems) as run_dir:
                self.assertIsNone(run_dir)
        self.assertIn("No space left", problems[0])
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.checkout_files(), before)

    def test_a_stage_dir_that_is_a_file_fails_setup(self):
        self.write(self.stage, "not a directory")
        problems = []
        with test_suite.staged_run(
            self.vignette, mock.Mock(stage_dir=self.stage), problems
        ) as run_dir:
            self.assertIsNone(run_dir)
        self.assertTrue(problems)

    def test_the_write_probe_targets_the_stage(self):
        args = mock.Mock(stage_dir=self.stage)
        with test_suite.staged_run(self.vignette, args, []) as run_dir:
            self.assertEqual(
                os.environ[test_suite.STAGE_WRITE_ENV], os.path.join(run_dir, "Testing")
            )
            # It exists before the run, so the probe can write there.
            self.assertTrue(os.path.isdir(os.environ[test_suite.STAGE_WRITE_ENV]))
        self.assertNotIn(test_suite.STAGE_WRITE_ENV, os.environ)

    def test_without_a_stage_dir_the_run_dir_is_the_checkout(self):
        with test_suite.staged_run(
            self.vignette, mock.Mock(stage_dir=None), []
        ) as run_dir:
            self.assertEqual(run_dir, self.vignette)
        self.assertFalse(os.path.exists(self.stage))

    def test_the_option_exists(self):
        args = test_suite.build_parser().parse_args(
            ["../", "--test_type", "ParaView", "--stage-dir", "/tmp/x"]
        )
        self.assertEqual(args.stage_dir, "/tmp/x")


class BaselinesFromTheCheckout(StagingBase):
    """Pre-review of #267: with --baseline-ref the baselines are found from
    the checkout's path, not the stage's, which is outside the repository."""

    def test_baseline_ref_with_a_stage(self):
        seen = {}

        def popen(cmd, env=None, cwd=None, **kw):
            seen.update(env=env, cwd=cwd, cmd=cmd)
            proc = mock.Mock(returncode=0, pid=424242)
            proc.wait.return_value = 0
            return proc

        ref_root = os.path.join(self.root, "ref")
        run_dir, _ = test_suite.stage_copy(self.vignette, self.stage)
        with mock.patch.object(test_suite, "REPO_ROOT", self.repo), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", ref_root
        ), mock.patch.object(test_suite.subprocess, "Popen", popen), mock.patch.object(
            test_suite, "build_run_command", lambda d, a: (["x", d], __file__)
        ), mock.patch.object(
            test_suite, "_group_gone", return_value=True
        ):
            test_suite.run_local_test(self.vignette, mock.Mock(), run_dir)
        self.assertEqual(
            seen["env"]["VV_BASELINE_DIR"],
            os.path.join(
                ref_root, "ParaView_Vignettes", "ex99_demo", "Testing", "Baseline"
            ),
        )
        self.assertEqual(seen["cmd"][1], run_dir)  # run from the stage
        # In the stage's own top directory, off the shared file system.
        self.assertEqual(seen["cwd"], os.path.dirname(os.path.dirname(run_dir)))

    def test_unstaged_runs_where_it_always_did(self):
        seen = {}

        def popen(cmd, env=None, cwd=None, **kw):
            seen.update(cwd=cwd)
            proc = mock.Mock(returncode=0, pid=424242)
            proc.wait.return_value = 0
            return proc

        with mock.patch.object(
            test_suite.subprocess, "Popen", popen
        ), mock.patch.object(
            test_suite, "build_run_command", lambda d, a: (["x"], __file__)
        ), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", None
        ), mock.patch.object(
            test_suite, "_group_gone", return_value=True
        ):
            test_suite.run_local_test(self.vignette, mock.Mock())
        self.assertIsNone(seen["cwd"])


class StagedWriteFlag(unittest.TestCase):
    """storage_probe_write_staged says a staged write was measured, so it is
    set only when one was (CodeRabbit on #267)."""

    def execute(self, probe):
        import run_tests

        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        env = dict(os.environ)
        env.pop("SLURM_JOB_ID", None)
        # patch.dict restores SLURM_JOB_ID, popped inside so no srun path runs.
        with mock.patch.dict(
            os.environ, {"VV_STAGE_WRITE_DIR": out}
        ), mock.patch.object(
            run_tests.storage_probe, "probe", return_value=dict(probe)
        ), mock.patch.object(
            run_tests, "job_owns_its_nodes", return_value=False
        ), mock.patch(
            "sys.stdout"
        ):
            os.environ.pop("SLURM_JOB_ID", None)
            return run_tests._execute(
                [sys.executable, "-c", "pass"], out, env, 60, announce_verdict=False
            )

    def test_a_failed_probe_is_not_called_staged(self):
        payload = self.execute(
            {"storage_probe_error": "no probe file", "storage_probe_s": 0.2}
        )
        self.assertNotIn("storage_probe_write_staged", payload)
        self.assertEqual(payload["storage_probe_error"], "no probe file")

    def test_a_measured_write_is(self):
        payload = self.execute({"storage_probe_write_ms": 3.0, "storage_probe_s": 0.2})
        self.assertTrue(payload["storage_probe_write_staged"])


class StageDirChecks(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)

    def main(self, *extra):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            test_suite.main([self.repo, "--test_type", "ParaView"] + list(extra))

    def test_a_relative_stage_is_made_absolute(self):
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.root)
        self.assertEqual(
            test_suite.check_stage_dir("stage", self.repo),
            os.path.join(self.root, "stage"),
        )

    def test_a_stage_overlapping_the_repository_is_refused(self):
        for stage in (self.repo, os.path.join(self.repo, "x"), self.root):
            with self.assertRaises(ValueError):
                test_suite.check_stage_dir(stage, self.repo)

    def test_main_refuses_it(self):
        self.main("--stage-dir", self.repo)

    def refused(self, stage):
        with self.assertRaises(ValueError):
            test_suite.check_stage_dir(stage, self.repo)
        # And once more as the run starts: it may have come after the check.
        vignette = os.path.join(self.repo, "ParaView_Vignettes", "ex99_demo")
        os.makedirs(vignette, exist_ok=True)
        before = os.listdir(stage)
        with self.assertRaises(ValueError):
            test_suite.stage_copy(vignette, stage)
        self.assertEqual(os.listdir(stage), before)

    def test_a_stage_others_can_write_to_is_refused(self):
        # /security-review of #267: its writer could rename the run's
        # directory and put their own script in its place.
        stage = os.path.join(self.root, "open")
        below = os.path.join(stage, "below")
        os.makedirs(below)
        link = os.path.join(self.root, "link")
        os.symlink(stage, link)
        for mode in (0o777, 0o702, 0o770):
            os.chmod(stage, mode)
            real = os.lstat
            # A group of the user's own, whatever group the test runs with.
            with mock.patch.object(
                test_suite.os, "lstat", lambda p, **k: self.regrouped(p, real(p, **k))
            ):
                for path in (stage, below, link):
                    with self.subTest(mode=oct(mode), path=path):
                        self.refused(path)

    @staticmethod
    def regrouped(path, st):
        if path == "/" or st.st_gid:
            return st
        return os.stat_result(st[:5] + (12345,) + st[6:])

    def test_a_stage_of_another_user_is_refused(self):
        stage = os.path.join(self.root, "theirs")
        os.mkdir(stage, 0o755)
        with self.owned_by({stage: os.geteuid() + 54321}):
            self.refused(stage)

    @staticmethod
    def owned_by(owners):
        """os.lstat with other owners for these paths."""
        real = os.lstat

        def lstat(path, **kwargs):
            st = real(path, **kwargs)
            if path in owners:
                st = os.stat_result(st[:4] + (owners[path],) + st[5:])
            return st

        return mock.patch.object(test_suite.os, "lstat", lstat)

    def test_nobody_is_not_taken_for_the_system(self):
        # In a user namespace that does not map root, "/", /tmp and every
        # other user's files all belong to nobody (65534). Sticky does not
        # help: its owner may rename what is in it.
        theirs = os.path.join(self.root, "theirs")
        os.mkdir(theirs)
        os.chmod(theirs, 0o1777)
        with self.owned_by({"/": 65534, "/tmp": 65534, theirs: 65534}):
            self.assertIsNone(test_suite._others_can_change("/tmp"))
            self.refused(theirs)

    def test_a_stage_that_goes_as_it_is_checked_is_refused(self):
        # Another user makes and removes the directory over and over: gone
        # for the check, there again (and theirs) for mkdtemp.
        vignette = os.path.join(self.repo, "ParaView_Vignettes", "ex99_demo")
        os.makedirs(vignette)
        stage = os.path.join(self.root, "flickers")
        with mock.patch.object(test_suite.os, "makedirs"), mock.patch.object(
            test_suite.tempfile, "mkdtemp", side_effect=AssertionError("used")
        ):
            with self.assertRaises(ValueError):
                test_suite.stage_copy(vignette, stage)

    def test_a_link_made_after_the_check_is_not_followed_again(self):
        # What was judged is what is used: whoever made the link could point
        # it elsewhere before the vignette's script is opened.
        vignette = os.path.join(self.repo, "ParaView_Vignettes", "ex99_demo")
        os.makedirs(vignette)
        real = os.path.join(self.root, "real")
        os.mkdir(real, 0o700)
        link = os.path.join(self.root, "link")
        os.symlink(real, link)
        run_dir, _ = test_suite.stage_copy(vignette, link)
        self.assertTrue(run_dir.startswith(real + os.sep), run_dir)

    def test_a_stage_that_cannot_be_judged_is_refused(self):
        with open(os.path.join(self.root, "file"), "w"):
            pass
        with self.assertRaises(ValueError):
            test_suite.check_stage_dir(os.path.join(self.root, "file", "x"), self.repo)

    def test_a_private_or_a_sticky_stage_is_taken(self):
        for mode in (0o700, 0o755, 0o1777):
            stage = os.path.join(self.root, "s{0:o}".format(mode))
            os.mkdir(stage)
            os.chmod(stage, mode)
            self.assertEqual(test_suite.check_stage_dir(stage, self.repo), stage)
        self.assertIsNone(test_suite._others_can_change("/tmp"))

    def test_a_new_stage_is_private_whatever_the_umask(self):
        vignette = os.path.join(self.repo, "ParaView_Vignettes", "ex99_demo")
        os.makedirs(vignette)
        stage = os.path.join(self.root, "new")
        self.addCleanup(os.umask, os.umask(0))
        test_suite.stage_copy(vignette, stage)
        self.assertEqual(os.stat(stage).st_mode & 0o777, 0o700)

    def test_a_link_into_the_checkout_made_after_the_check_is_refused(self):
        # CodeRabbit on #267: copytree was given a destination inside its own
        # source.
        vignette = os.path.join(self.repo, "ParaView_Vignettes", "ex99_demo")
        os.makedirs(vignette)
        stage = os.path.join(self.root, "stage")
        test_suite.check_stage_dir(stage, self.repo)
        for target in (vignette, self.repo, self.root):
            for path in (stage, os.path.join(stage, "below")):
                if (target, path) == (self.root, os.path.join(stage, "below")):
                    continue  # beside the checkout: a stage like any other
                with self.subTest(target=target, path=path):
                    os.symlink(target, stage)
                    with self.assertRaisesRegex(ValueError, "overlaps"):
                        test_suite.stage_copy(vignette, path)
                    os.remove(stage)
                    self.assertEqual(os.listdir(vignette), [])
                    self.assertFalse(os.path.exists(os.path.join(target, "below")))

    def test_more_than_one_node_is_refused(self):
        self.main("--stage-dir", os.path.join(self.root, "stage"), "--nodes", "2")

    def test_where_the_vignette_may_leave_this_node(self):
        # Pre-review of #267: auto picks srun without mpirun; a salloc shell
        # on a login node has SLURM_JOB_ID but is not the job's node.
        leave = test_suite.stage_may_leave_this_node

        def a(launcher="auto", machine="local"):
            return mock.Mock(launcher=launcher, machine=machine, ranks=1, nodes=1)

        srun_only = (
            lambda name: "/usr/bin/srun" if name == "srun" else None
        )  # noqa: E731
        import run_tests

        # Not a pre/post GPU node, wherever the test runs (pre-review).
        no_ppn = mock.patch.object(run_tests, "is_ppn_node", lambda: False)
        no_ppn.start()
        self.addCleanup(no_ppn.stop)
        with mock.patch.object(run_tests.shutil, "which", srun_only), mock.patch.dict(
            os.environ, {"MPI_EXEC_PATH": "", "SRUN_PATH": ""}
        ):
            self.assertTrue(leave(a(), {"SLURM_JOB_ID": "5"}))  # salloc shell
            self.assertIsNone(leave(a(), {"SLURMD_NODENAME": "nid1"}))
            self.assertTrue(
                leave(a(), {"SLURMD_NODENAME": "nid1", "SLURM_JOB_NUM_NODES": "2"})
            )
        with mock.patch.object(
            run_tests.shutil, "which", lambda name: None
        ), mock.patch.dict(os.environ, {"MPI_EXEC_PATH": "", "SRUN_PATH": ""}):
            self.assertIsNone(leave(a(), {}))  # a workstation
        # mpirun found through MPI_EXEC_PATH only, as run_tests.py finds it.
        mpi = os.path.join(self.root, "mpi")
        os.makedirs(mpi)
        with open(os.path.join(mpi, "mpirun"), "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(os.path.join(mpi, "mpirun"), 0o755)
        with mock.patch.object(run_tests.shutil, "which", srun_only), mock.patch.dict(
            os.environ, {"MPI_EXEC_PATH": mpi, "SRUN_PATH": ""}
        ):
            self.assertIsNone(leave(a(), {"SLURM_JOB_ID": "5"}))
            self.assertTrue(leave(a(machine="shaheen"), {}))
            self.assertTrue(leave(a(launcher="srun"), {}))
            self.assertIsNone(leave(a(launcher="mpirun"), {}))

    def test_outside_an_allocation_a_cluster_run_is_refused(self):
        # Pre-review of #267: srun or VisIt's engine would run elsewhere.
        stage = os.path.join(self.root, "stage")
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("SLURM_JOB_ID", "SLURMD_NODENAME")
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.main("--stage-dir", stage, "--launcher", "srun")
            self.main("--stage-dir", stage, "--machine", "shaheen")

    def test_windows_is_refused(self):
        with mock.patch.object(test_suite.os, "name", "nt"):
            self.main("--stage-dir", os.path.join(self.root, "stage"))


class RunTestStaging(StagingBase):
    """run_test with staging: the clock and the failure paths."""

    def run_test(self, run_result, problems=(), setup_fails=False):
        clock = {"t": 1000.0}
        captured = {}

        def tick(seconds):
            clock["t"] += seconds

        real_copy, real_back = test_suite.stage_copy, test_suite.copy_back

        def copy(test_dir, root):
            tick(500)  # slow shared file system: must not be timed
            if setup_fails:
                raise OSError(13, "Permission denied")
            return real_copy(test_dir, root)

        def back(run_dir, test_dir, snapshot):
            tick(500)
            return list(problems) or real_back(run_dir, test_dir, snapshot)

        def local(test_dir, args, run_dir=None, keep=None):
            captured["ran_in"] = run_dir
            captured["checkout"] = test_dir
            tick(7)
            return dict(run_result)

        class Stop(Exception):
            pass

        def gather(name, start, stop, run_result=None, before=None):
            captured.update(elapsed=stop - start, run_result=run_result)
            raise Stop

        args = mock.Mock(submit=False, generate_metrics=False, stage_dir=self.stage)
        with mock.patch.object(
            test_suite.time, "time", lambda: clock["t"]
        ), mock.patch.object(test_suite, "stage_copy", copy), mock.patch.object(
            test_suite, "copy_back", back
        ), mock.patch.object(
            test_suite, "run_local_test", local
        ), mock.patch.object(
            test_suite, "gather_metrics", gather
        ), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch(
            "sys.stdout"
        ):
            try:
                test_suite.run_test(self.vignette, "ex99_demo", args)
            except Stop:
                pass
        return captured

    def test_the_clock_leaves_out_staging(self):
        captured = self.run_test({"succeeded": True})
        self.assertEqual(captured["elapsed"], 7)
        self.assertNotEqual(captured["ran_in"], self.vignette)
        self.assertEqual(captured["checkout"], self.vignette)

    def test_a_failed_copy_back_fails_only_this_vignette(self):
        captured = self.run_test({"succeeded": True}, problems=["disk full"])
        # Nothing measured or compared (CodeRabbit on #267): the verdict is
        # the written result.
        self.assertNotIn("run_result", captured)
        written = test_suite.read_run_result(os.path.join(self.vignette, "Testing"))
        self.assertFalse(written["succeeded"])
        self.assertEqual(written["staging_error"], "disk full")

    def test_a_failed_setup_runs_nothing_and_records_nothing(self):
        captured = self.run_test({"succeeded": True}, setup_fails=True)
        self.assertNotIn("ran_in", captured)
        self.assertNotIn("elapsed", captured)  # no record appended
        written = test_suite.read_run_result(os.path.join(self.vignette, "Testing"))
        self.assertFalse(written["succeeded"])
        self.assertIn("Permission denied", written["staging_error"])


class Scope(unittest.TestCase):
    def test_staged_times_have_their_own_history(self):
        import drift

        staged = {"test_name": "ex01", "output_staged": True}
        plain = {"test_name": "ex01"}
        self.assertNotEqual(
            drift.history_key("execution_time", staged),
            drift.history_key("execution_time", plain),
        )


class JobScriptCleanup(unittest.TestCase):
    """The Shaheen suites keep, beside the clone, a stage that still holds a
    run directory at exit (its files did not come back), and remove an empty
    one. Run under pipefail, as the job scripts are (CodeRabbit on #267: a
    find | grep -q scan could pick deletion on SIGPIPE)."""

    SCRIPTS = (
        "shaheen_pv_suite.sbat",
        "shaheen_visit_suite.sbat",
        "shaheen_ppn_pv_suite.sbat",
        "shaheen_ppn_visit_suite.sbat",
    )

    def cleanup_function(self, script):
        with open(os.path.join(HERE, script)) as fh:
            text = fh.read()
        self.assertIn("set -o pipefail", text)
        start = text.index("stage_writers() {")
        end = text.index("\n}\n", text.index("stage_cleanup() {", start)) + 3
        return text[start:end]

    def run_cleanup(self, script, leftover):
        root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        stage = os.path.join(root, "stage")
        os.makedirs(stage)
        if leftover:
            for i in range(50):
                os.makedirs(
                    os.path.join(
                        stage,
                        "vv-run-{0}".format(i),
                        "ParaView_Vignettes",
                        "ex01",
                        "output",
                    )
                )
        body = "set -euo pipefail\n" + self.cleanup_function(script) + "stage_cleanup\n"
        env = dict(
            os.environ,
            STAGE_OWNED=stage,
            STAGE_REPO=os.path.join(root, "repo"),
            # Submitted from <clone>/Testing, as the scripts say: the copy
            # must not land inside the clone, where the history walkers
            # would find its records (pre-review of #267).
            SLURM_SUBMIT_DIR=os.path.join(root, "repo", "Testing"),
            SLURM_JOB_ID="77",
        )
        subprocess.run(["bash", "-c", body], env=env, check=True, capture_output=True)
        self.assertFalse(os.path.exists(os.path.join(root, "repo")))
        kept = os.path.join(
            root, "vv-stage-kept-77", "vv-run-0", "ParaView_Vignettes", "ex01", "output"
        )
        return os.path.exists(stage), os.path.isdir(kept)

    def test_a_stage_with_leftovers_is_kept_and_an_empty_one_removed(self):
        for script in self.SCRIPTS:
            with self.subTest(script=script):
                self.assertEqual(self.run_cleanup(script, leftover=True), (False, True))
                self.assertEqual(
                    self.run_cleanup(script, leftover=False), (False, False)
                )

    def job(self, script, inside="", fake_cp="", proc="/proc/"):
        """Run the script's cleanup on a stage it made, in a job of its own.
        `inside` runs first, with $STAGE_OWNED set."""
        root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        stage = os.path.join(root, "stage")
        run = os.path.join(stage, "vv-run-0")
        os.makedirs(run)
        with open(os.path.join(run, "out"), "w") as handle:
            handle.write("early")
        body = "set -o pipefail\n{0}{1}{2}\nstage_cleanup\n".format(
            self.cleanup_function(script).replace("/proc/", proc), fake_cp, inside
        )
        env = dict(
            os.environ,
            STAGE_OWNED=stage,
            STAGE_REPO=os.path.join(root, "repo"),
            SLURM_JOB_ID="77",
            ROOT=root,
        )
        done = subprocess.run(
            ["bash", "-c", body], env=env, capture_output=True, text=True, timeout=60
        )
        return stage, os.path.join(root, "vv-stage-kept-77"), done.stderr

    # A rank of the run in its own session, which writes when told to stop.
    WRITER = (
        "VV_LAUNCHER_NOTE=$STAGE_OWNED/vv-run-0/note setsid bash -c '"
        'trap "sleep 0.5; echo late >> $STAGE_OWNED/vv-run-0/out; exit" TERM; '
        "echo $$ > $ROOT/pid; while :; do sleep 0.1; done' >/dev/null 2>&1 &\n"
        "while [ ! -s $ROOT/pid ]; do sleep 0.05; done\n"
    )

    @unittest.skipUnless(os.path.isdir("/proc/self"), "/proc")
    def test_what_still_writes_is_stopped_before_the_copy(self):
        for script in self.SCRIPTS:
            with self.subTest(script=script):
                stage, kept, _ = self.job(script, self.WRITER)
                with open(os.path.join(os.path.dirname(stage), "pid")) as handle:
                    pid = int(handle.read())
                self.assertGreater(pid, 1)
                running = _is_running(pid)
                if running:
                    os.kill(pid, 9)
                self.assertFalse(running)
                with open(os.path.join(kept, "vv-run-0", "out")) as handle:
                    self.assertIn("late", handle.read())
                self.assertFalse(os.path.exists(stage))

    def test_a_writer_that_cannot_be_stopped_keeps_the_stage(self):
        for script in self.SCRIPTS:
            with self.subTest(script=script):
                stage, kept, said = self.job(
                    script, "stop_stage_writers() { return 1; }"
                )
                self.assertTrue(os.path.isdir(stage))
                self.assertTrue(os.path.isdir(kept))
                self.assertIn("may be partial", said)

    def test_where_proc_cannot_be_read_the_stage_stays(self):
        # Pre-review of #267: no answer was taken as "no writer".
        for script in self.SCRIPTS:
            with self.subTest(script=script):
                stage, kept, said = self.job(script, proc="/no-such-proc/")
                self.assertTrue(os.path.isdir(stage))
                self.assertTrue(os.path.isdir(kept))
                self.assertIn("may be partial", said)

    def test_a_copy_that_failed_is_called_partial(self):
        for script in self.SCRIPTS:
            with self.subTest(script=script):
                stage, _, said = self.job(script, fake_cp="cp() { return 1; }\n")
                self.assertTrue(os.path.isdir(stage))
                self.assertIn("what is there is partial", said)

    def test_the_stage_is_one_the_script_made(self):
        # CodeRabbit on #267: a directory already at a path made of the job's
        # number would have been copied and removed with all that was in it.
        for script in self.SCRIPTS:
            with open(os.path.join(HERE, script)) as fh:
                text = fh.read()
            start = text.index("STAGE=${VV_STAGE_DIR")
            block = text[start : text.index("STAGE_REPO=", start)]
            for given in ("", "/some/where"):
                with self.subTest(script=script, given=given):
                    out = subprocess.run(
                        ["bash", "-c", block + 'echo "$STAGE|$STAGE_OWNED"'],
                        env=dict(os.environ, VV_STAGE_DIR=given, SLURM_JOB_ID="77x"),
                        capture_output=True,
                        text=True,
                        check=True,
                    ).stdout.strip()
                    stage, owned = out.split("|")
                    if given:
                        self.assertEqual((stage, owned), (given, ""))
                        continue
                    self.addCleanup(shutil.rmtree, stage, True)
                    self.assertEqual(stage, owned)
                    self.assertTrue(stage.startswith("/tmp/vv-stage-77x."))
                    self.assertEqual(os.listdir(stage), [])

    def test_the_stage_is_named_as_the_suite_will_name_it(self):
        # stage_writers looks for the stage's path in the environment of the
        # run's processes, and the suite put the resolved one there.
        root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        os.mkdir(os.path.join(root, "real"), 0o700)
        os.symlink("real", os.path.join(root, "tmp"))
        for script in self.SCRIPTS:
            with self.subTest(script=script), open(os.path.join(HERE, script)) as fh:
                text = fh.read()
                start = text.index("STAGE=${VV_STAGE_DIR")
                block = text[start : text.index("STAGE_REPO=", start)]
                block = block.replace('"/tmp/', '"{0}/tmp/'.format(root))
                env = dict(os.environ, SLURM_JOB_ID="7", VV_STAGE_DIR="")
                stage = subprocess.run(
                    ["bash", "-c", block + 'echo "$STAGE_OWNED"'],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
                self.assertTrue(stage.startswith(root), stage)
                repo = os.path.join(root, "repo")
                self.assertEqual(stage, test_suite.check_stage_dir(stage, repo))

    def test_the_time_limit_warns_the_script_first(self):
        # Pre-review of #267: the stop and the copy back need more than
        # Slurm's KillWait; the batch shell gets TERM 3 minutes early.
        for script in self.SCRIPTS:
            with open(os.path.join(HERE, script)) as fh:
                self.assertRegex(fh.read(), r"(?m)^#SBATCH --signal=B:TERM@\d+")


class JobScriptStop(unittest.TestCase):
    """Pre-review of #267: on scancel the job script's EXIT trap ran while
    the suite was still copying back. It must wait for the suite first."""

    def blocks(self, script):
        with open(os.path.join(HERE, script)) as fh:
            text = fh.read()
        cleanup = JobScriptCleanup().cleanup_function(script)
        start = text.index("SUITE_PID=\n")
        end = text.index("\n}\n", text.index("run_suite() {", start)) + 3
        return cleanup, text[start:end]

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX signals")
    def test_the_stage_is_cleaned_only_after_the_suite_stopped(self):
        import signal

        for script in JobScriptCleanup.SCRIPTS:
            with self.subTest(script=script):
                root = os.path.realpath(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, root, True)
                stage = os.path.join(root, "stage")
                os.makedirs(stage)
                ready = os.path.join(root, "ready")
                cleanup, helper = self.blocks(script)
                # The "suite" takes a second to stop, then leaves a run
                # directory behind, as a copy back cut short would.
                suite = os.path.join(root, "suite.sh")
                with open(suite, "w") as fh:
                    fh.write(
                        "sleep 30 >/dev/null 2>&1 & child=$!\n"
                        "trap 'kill $child; sleep 1; "
                        'mkdir -p "$STAGE_OWNED/vv-run-late"; exit 143\' TERM\n'
                        "touch {0}\nwait\n".format(ready)
                    )
                body = (
                    "set -o pipefail\n"
                    + cleanup
                    + "trap stage_cleanup EXIT\n"
                    + helper
                    + "run_suite bash {0}\necho after-suite\n".format(suite)
                )
                env = dict(
                    os.environ,
                    STAGE_OWNED=stage,
                    STAGE_REPO=os.path.join(root, "repo"),
                    SLURM_SUBMIT_DIR=root,
                    SLURM_JOB_ID="78",
                )
                proc = subprocess.Popen(
                    ["bash", "-c", body], env=env, stdout=subprocess.PIPE, text=True
                )
                for _ in range(200):
                    if os.path.exists(ready):
                        break
                    time.sleep(0.05)
                proc.send_signal(signal.SIGTERM)
                out, _ = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 143)
                self.assertNotIn("after-suite", out)
                # The leftover was made before the cleanup ran, so it was kept.
                kept = os.path.join(root, "vv-stage-kept-78", "vv-run-late")
                self.assertTrue(os.path.isdir(kept))
                self.assertFalse(os.path.exists(stage))


class DisplayWrapperStop(unittest.TestCase):
    """/code-review of #267: Scripts/run_with_display.sh (ex11 on Shaheen)
    passes SIGTERM on and waits for its command, so the job script's clean-up
    cannot run while the suite is still copying back."""

    @unittest.skipUnless(shutil.which("Xvfb"), "needs Xvfb")
    def test_term_is_passed_on_and_the_command_waited_for(self):
        import signal

        root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        ready, done = os.path.join(root, "ready"), os.path.join(root, "done")
        command = os.path.join(root, "cmd.sh")
        with open(command, "w") as fh:
            fh.write(
                "sleep 30 >/dev/null 2>&1 & child=$!\n"
                "trap 'kill $child; sleep 1; touch {0}; exit 7' TERM\n"
                "touch {1}\nwait\n".format(done, ready)
            )
        wrapper = os.path.join(os.path.dirname(HERE), "Scripts", "run_with_display.sh")
        proc = subprocess.Popen(
            ["bash", wrapper, "bash", command],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(400):
            if os.path.exists(ready):
                break
            time.sleep(0.05)
        self.assertTrue(os.path.exists(ready), "the command never started")
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=30), 7)  # the command's own status
        self.assertTrue(os.path.exists(done))  # it finished before the wrapper


class JobScriptNoStartAfterStop(unittest.TestCase):
    """Pre-review of #267: a TERM between two suites (VisIt's main suite and
    ex11 under Xvfb) must not start the second."""

    def test_no_suite_starts_once_stopped(self):
        for script in JobScriptCleanup.SCRIPTS:
            with self.subTest(script=script):
                _, helper = JobScriptStop.blocks(None, script)
                body = helper + "STOPPED=1\nrun_suite echo started\necho after\n"
                done = subprocess.run(
                    ["bash", "-c", body], capture_output=True, text=True, timeout=30
                )
                self.assertEqual(done.returncode, 143)
                self.assertNotIn("started", done.stdout)


class GroupStop(unittest.TestCase):
    """Re-review of #267: SIGTERM stops run_tests.py's children too (pvbatch,
    srun), before output moves back."""

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_sigterm_stops_the_grandchild(self):
        import signal
        import threading

        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        pidfile = os.path.join(root, "pid")
        # The grandchild ignores SIGTERM, like srun or pvbatch tearing down;
        # the leader exits at once (round 3 of the #267 review). It writes
        # its pid only once TERM is ignored, so the signal cannot come first
        # (CodeRabbit on #267); exec keeps the ignored TERM in sleep.
        script = (
            "bash -c 'trap \"\" TERM; echo $$ > {0}; exec sleep 300' & wait".format(
                pidfile
            )
        )
        stop_handlers(self)

        def kill_when_started():
            for _ in range(600):  # up to 30 s on a loaded runner
                if os.path.exists(pidfile) and open(pidfile).read().strip():
                    break
                time.sleep(0.05)
            os.kill(os.getpid(), signal.SIGTERM)

        threading.Thread(target=kill_when_started, daemon=True).start()
        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", script], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None), mock.patch.object(
            test_suite, "STOP_GRACE", 1
        ):
            with self.assertRaises(SystemExit):
                test_suite.run_local_test(root, mock.Mock())
        pid = int(open(pidfile).read())
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            os.kill(pid, 9)
            self.fail("the grandchild sleep was left running")


class LeftRunning(StagingBase):
    """CodeRabbit on #267: processes still there after SIGKILL may still
    write, so the stage is kept and nothing is copied back."""

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_group_that_outlives_sigkill_is_reported(self):
        process = mock.Mock(pid=424242)
        process.wait.return_value = 0
        # killpg(pid, 0) keeps succeeding: the group never goes away.
        with mock.patch.object(test_suite.os, "killpg") as killpg, mock.patch.object(
            test_suite, "KILL_WAIT", 0.2
        ):
            self.assertFalse(test_suite.stop_process_group(process, grace=0.2))
        import signal

        self.assertIn(mock.call(424242, signal.SIGKILL), killpg.call_args_list)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_group_that_needed_sigkill_counts_as_left_running(self):
        # Pre-review of #267: srun's ranks are outside the group, so a group
        # gone after SIGKILL says nothing about them.
        # Ready only once TERM is ignored, and exec keeps it ignored in sleep
        # with no shell left to reap (CodeRabbit on #267: a fixed sleep let a
        # slow start take the TERM).
        child = subprocess.Popen(
            ["bash", "-c", "trap '' TERM; echo ready; exec sleep 30"],
            start_new_session=True,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(child.stdout.close)
        self.assertEqual(child.stdout.readline().strip(), "ready")
        self.assertFalse(test_suite.stop_process_group(child, grace=0.5))
        with self.assertRaises(OSError):
            os.killpg(child.pid, 0)  # it is gone all the same

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_group_that_ends_is_not(self):
        child = subprocess.Popen(["sleep", "30"], start_new_session=True)
        self.assertTrue(test_suite.stop_process_group(child, grace=2))

    def test_the_stage_is_kept_and_nothing_copied(self):
        args, problems = mock.Mock(stage_dir=self.stage), []
        stopped = SystemExit(143)
        setattr(stopped, test_suite.LEFT_RUNNING, "group 7 still there")
        with self.assertRaises(SystemExit), mock.patch("sys.stdout"):
            with test_suite.staged_run(self.vignette, args, problems) as run_dir:
                self.write(os.path.join(run_dir, "output", "f.png"), "x")
                raise stopped
        self.assertIn("group 7 still there", problems[0])
        self.assertTrue(os.path.isfile(os.path.join(run_dir, "output", "f.png")))
        self.assertFalse(os.path.exists(os.path.join(self.vignette, "output", "f.png")))

    def test_run_local_test_marks_the_exception(self):
        class Stop(BaseException):
            pass

        proc = mock.Mock(pid=99)
        proc.wait.side_effect = Stop()
        with mock.patch.object(
            test_suite, "build_run_command", lambda d, a: (["x"], __file__)
        ), mock.patch.object(
            test_suite.subprocess, "Popen", return_value=proc
        ), mock.patch.object(
            test_suite, "stop_process_group", return_value=False
        ), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", None
        ):
            with self.assertRaises(Stop) as caught:
                test_suite.run_local_test(self.vignette, mock.Mock())
        self.assertIn("group 99", getattr(caught.exception, test_suite.LEFT_RUNNING))


class StagingErrorPrecedence(StagingBase):
    """CodeRabbit on #267: files that did not come back fail the vignette,
    even one that skipped, and are never blessed."""

    PAYLOAD = {
        "succeeded": False,
        "returncode": 0,
        "skipped": True,
        "skip_reason": "no VisItSiloReader",
        "staging_error": "1 file(s) could not be copied back",
    }

    def write_result(self, payload):
        test_suite.write_run_result_file(
            os.path.join(self.vignette, "Testing"), payload
        )

    def test_the_exit_gate_fails_it(self):
        self.write_result(self.PAYLOAD)
        with mock.patch("sys.stdout"):
            self.assertTrue(
                test_suite.check_failure(os.path.join(self.vignette, "Testing"), False)
            )

    def test_an_ordinary_skip_still_passes(self):
        payload = dict(self.PAYLOAD, succeeded=True)
        del payload["staging_error"]
        self.write_result(payload)
        with mock.patch("sys.stdout"):
            self.assertFalse(
                test_suite.check_failure(os.path.join(self.vignette, "Testing"), False)
            )

    def test_the_report_fails_it_not_skips_it(self):
        self.write_result(self.PAYLOAD)
        written = os.path.join(HERE, "ParaView_unit-test-stage_summary_report.json")
        self.addCleanup(lambda: os.path.exists(written) and os.remove(written))
        with mock.patch("sys.stdout"):
            report = test_suite.create_summary_report(
                os.path.dirname(self.vignette),
                "ParaView",
                "unit-test-stage",
                False,
                check_performance=False,
            )
        self.assertTrue(report["any_tests_failed"])
        self.assertEqual(report["skipped_tests"], [])
        failure = report["failed_runs"][0]["ex99_demo"]
        self.assertIn("staging", failure["detail"])

    def test_nothing_is_blessed_after_a_failed_copy_back(self):
        class Blessed(Exception):
            pass

        class Compared(Exception):
            pass

        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView", "--bless", "--no-metrics"]
        )
        args.stage_dir = self.stage
        with mock.patch.object(
            test_suite,
            "run_local_test",
            lambda *a, **k: {"succeeded": True, "vignette_status": "ok"},
        ), mock.patch.object(
            test_suite, "copy_back", lambda *a: ["disk full"]
        ), mock.patch.object(
            test_suite, "bless_test", side_effect=Blessed
        ), mock.patch.object(
            test_suite, "baseline_root", side_effect=Compared
        ), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch(
            "sys.stdout"
        ):
            # Neither blessed nor compared (CodeRabbit on #267).
            test_suite.run_test(self.vignette, "ex99_demo", args)
            with mock.patch.object(test_suite, "copy_back", lambda *a: []):
                with self.assertRaises(Blessed):  # a clean copy back is blessed
                    test_suite.run_test(self.vignette, "ex99_demo", args)


class GateScope(unittest.TestCase):
    """Re-review of #267: the gate and the speed index compare staged times
    only with staged ones, in either order."""

    def frame(self, staged_flags, times):
        import pandas as pd

        rows = []
        for i, (flag, t) in enumerate(zip(staged_flags, times)):
            row = {
                "timestamp": "2026-12-1{0}".format(i),
                "metrics_schema": 10,
                "execution_time": t,
                "machine_info": {"paraview_version": "6.2.1"},
            }
            if flag:
                row["output_staged"] = True
            rows.append(row)
        return pd.DataFrame(rows)

    def changes(self, frame):
        import metrics

        with mock.patch("sys.stdout"):
            result = metrics.detect_significant_changes(frame)
        return bool(result) and result.get("metric") == "execution_time"

    def test_staged_then_unstaged_is_not_a_change(self):
        # A slowdown in both orders, so comparing the two rows would flag it
        # (CodeRabbit on #267: 14 s then 10 s could not show a wrong compare).
        self.assertFalse(self.changes(self.frame([True, False], [10.0, 14.0])))
        self.assertFalse(self.changes(self.frame([False, True], [10.0, 14.0])))

    def test_two_unstaged_runs_are_still_compared(self):
        self.assertTrue(self.changes(self.frame([False, False], [10.0, 14.0])))

    def test_the_run_charts_fade_unstaged_runs_beside_a_staged_latest(self):
        import json

        import plot_metrics

        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        runs = {
            "2026-12-10T00:00:00": {"metrics_schema": 9, "execution_time": 14.0},
            "2026-12-11T00:00:00": {
                "metrics_schema": 10,
                "execution_time": 10.0,
                "output_staged": True,
            },
        }
        with open(os.path.join(root, "performance_metrics_site-a.json"), "w") as fh:
            json.dump(runs, fh)
        rows = plot_metrics.load_history(root)["site-a"]
        self.assertIn("execution_time", rows[0]["other_scope"])
        self.assertNotIn("execution_time", rows[1]["other_scope"])
        # And the charts act on it: execution time is not schema-sensitive,
        # which used to return before the scope was looked at.
        self.assertTrue(plot_metrics._not_comparable(rows[0], "execution_time"))
        self.assertFalse(plot_metrics._not_comparable(rows[1], "execution_time"))

    def test_the_latest_bars_keep_a_staged_machine_and_say_so(self):
        import plot_metrics

        def row(config, t, staged):
            rec = {
                "version": "6.2.1",
                "timestamp": "2026-12-14",
                "legacy": False,
                "execution_time": t,
                "other_scope": set(),
            }
            if staged:
                rec["output_staged"] = True
            return rec

        # Two unstaged machines and one staged: a majority vote dropped it.
        history = {
            "ibex": [row("ibex", 12.0, False)],
            "ws": [row("ws", 9.0, False)],
            "shaheen": [row("shaheen", 10.0, True)],
        }
        fig, axis = mock.MagicMock(), mock.MagicMock()
        with mock.patch.object(
            plot_metrics.plt, "subplots", return_value=(fig, axis)
        ), mock.patch.object(plot_metrics.plt, "close"):
            plot_metrics._latest_figure(
                history, "execution_time", "Execution time (s)", "ex01", "x.png"
            )
        self.assertEqual(len(axis.barh.call_args[0][1]), 3)
        texts = [c[0][2] for c in axis.text.call_args_list]
        self.assertEqual(sum("staged" in t for t in texts), 1)
        self.assertIn("staged: the run wrote", axis.set_title.call_args[0][0])

    def test_a_first_staged_run_does_not_fail_the_gate_on_cpu(self):
        # Pre-review of #267: staging takes out the wait for /scratch, so CPU
        # percentage (CPU seconds over wall time) rose 25% against the
        # unstaged run before it and failed the gate. Every metric is
        # compared only between runs staged alike.
        import metrics
        import pandas as pd

        def row(day, t, staged):
            r = {
                "timestamp": "2026-12-1{0}".format(day),
                "metrics_schema": 10,
                "execution_time": t,
                "cpu_usage_percent": 8000.0 / t,
                "cpu_measurement_scope": "child-tree-sampled",
                "machine_info": {"paraview_version": "6.2.1"},
            }
            if staged:
                r["output_staged"] = True
            return r

        for flags in ([False, True], [True, False]):
            frame = pd.DataFrame([row(1, 100.0, flags[0]), row(2, 80.0, flags[1])])
            with mock.patch("sys.stdout"):
                result = metrics.detect_significant_changes(frame)
            self.assertFalse(result and result.get("Performance_stable") is False)
        # Positive control: the same pair, both unstaged, fails.
        frame = pd.DataFrame([row(1, 100.0, False), row(2, 80.0, False)])
        with mock.patch("sys.stdout"):
            result = metrics.detect_significant_changes(frame)
        self.assertIs(result.get("Performance_stable"), False)

    def test_every_figure_has_a_history_per_staging(self):
        import drift

        staged = {"test_name": "ex01", "output_staged": True, "io_scope": "proc"}
        plain = {"test_name": "ex01", "io_scope": "proc"}
        for metric in drift.METRICS:
            self.assertNotEqual(
                drift.history_key(metric, staged), drift.history_key(metric, plain)
            )

    def test_the_run_charts_fade_every_figure_staged_otherwise(self):
        import json

        import dashboard
        import plot_metrics

        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        runs = {
            "2026-12-10T00:00:00": {"metrics_schema": 10, "cpu_usage_percent": 80.0},
            "2026-12-11T00:00:00": {
                "metrics_schema": 10,
                "cpu_usage_percent": 100.0,
                "output_staged": True,
            },
        }
        with open(os.path.join(root, "performance_metrics_site-a.json"), "w") as fh:
            json.dump(runs, fh)
        rows = plot_metrics.load_history(root)["site-a"]
        self.assertTrue(plot_metrics._not_comparable(rows[0], "cpu_usage_percent"))
        self.assertFalse(plot_metrics._not_comparable(rows[1], "cpu_usage_percent"))
        why = dashboard.comparable_rows(sorted(runs.items()), "io_write_mb")
        self.assertEqual(why, [])  # no such figure recorded
        runs_io = [
            (ts, dict(r, io_write_mb=w))
            for (ts, r), w in zip(sorted(runs.items()), (32.0, 0.0))
        ]
        why = dashboard.comparable_rows(runs_io, "io_write_mb")
        self.assertIn("not staged", why[0][3])
        self.assertEqual(why[1][3], "")


class SecondReview(StagingBase):
    """CodeRabbit's second review of #267 (15 Dec 2026), by class."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    def args(self, *extra, staged=True):
        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView"] + list(extra)
        )
        args.stage_dir = self.stage if staged else None
        return args

    # -- A: a failure of the suite is recorded, never excused or measured --
    def test_a_staging_failure_is_not_gpu_exempt(self):
        for field in ("staging_error", "interrupted"):
            with self.subTest(field=field):
                test_suite.write_run_result_file(
                    self.testing, {"succeeded": False, "returncode": 0, field: "x"}
                )
                with mock.patch.object(
                    test_suite, "is_gpu_test_allowed_to_fail", lambda d: True
                ), mock.patch("sys.stdout"):
                    self.assertFalse(
                        test_suite.gpu_exemption_applies(self.testing, True)
                    )
                    self.assertTrue(test_suite.check_failure(self.testing, True))

    def test_the_report_does_not_exempt_a_staging_failure(self):
        test_suite.write_run_result_file(
            self.testing, {"succeeded": False, "returncode": 0, "staging_error": "x"}
        )
        written = os.path.join(HERE, "ParaView_unit-test-gpu_summary_report.json")
        self.addCleanup(lambda: os.path.exists(written) and os.remove(written))
        with mock.patch.object(
            test_suite, "is_gpu_test_allowed_to_fail", lambda d: True
        ), mock.patch("sys.stdout"):
            report = test_suite.create_summary_report(
                os.path.dirname(self.vignette),
                "ParaView",
                "unit-test-gpu",
                True,
                check_performance=False,
            )
        self.assertTrue(report["any_tests_failed"])
        self.assertIn("staging", report["failed_runs"][0]["ex99_demo"]["detail"])

    def test_a_result_that_cannot_be_written_is_kept_and_the_old_one_whole(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": True})
        with mock.patch.object(
            test_suite.json, "dump", side_effect=OSError(122, "Disk quota exceeded")
        ), mock.patch("sys.stdout"):
            test_suite.write_run_result_file(
                self.testing, {"succeeded": False, "staging_error": "quota"}
            )  # must not raise
        with open(os.path.join(self.testing, test_suite.RUN_RESULT_FILENAME)) as fh:
            self.assertEqual(json.load(fh), {"succeeded": True})  # not truncated
        self.assertEqual(
            test_suite.read_run_result(self.testing)["staging_error"], "quota"
        )
        with mock.patch("sys.stdout"):
            self.assertTrue(test_suite.check_failure(self.testing, False))
        self.assertFalse(
            [n for n in os.listdir(self.testing) if n.endswith(test_suite.COPY_SUFFIX)]
        )

    def test_a_stopped_run_records_that_it_stopped(self):
        for staged in (True, False):
            with self.subTest(staged=staged):
                test_suite.write_run_result_file(self.testing, {"succeeded": True})

                def stopped(*a, **k):
                    raise SystemExit(143)

                with mock.patch.object(
                    test_suite, "run_local_test", stopped
                ), mock.patch.object(
                    test_suite, "repo_state", lambda: None
                ), mock.patch(
                    "sys.stdout"
                ):
                    with self.assertRaises(SystemExit):
                        test_suite.run_test(
                            self.vignette, "ex99_demo", self.args(staged=staged)
                        )
                result = test_suite.read_run_result(self.testing)
                self.assertFalse(result["succeeded"])
                self.assertEqual(result["interrupted"], "SIGTERM")
                with mock.patch("sys.stdout"):
                    self.assertTrue(test_suite.check_failure(self.testing, False))

    def test_a_failed_copy_back_appends_nothing_to_the_history(self):
        # The whole run, comparisons and history included (CodeRabbit on
        # #267: stopping it early would hide a record made anyway). A clean
        # copy back is the control: its record is appended.
        for back, appended in ((["disk full"], False), ([], True)):
            with mock.patch.object(
                test_suite, "run_local_test", lambda *a, **k: {"succeeded": True}
            ), mock.patch.object(
                test_suite, "copy_back", lambda *a, back=back: list(back)
            ), mock.patch.object(
                test_suite, "repo_state", lambda: None
            ), mock.patch.object(
                test_suite, "log_performance"
            ) as log, mock.patch(
                "sys.stdout"
            ) as out:
                test_suite.run_test(self.vignette, "ex99_demo", self.args())
            self.assertEqual(log.called, appended, back)
            if not appended:
                printed = "".join(str(c) for c in out.write.call_args_list)
                self.assertIn("nothing was compared, blessed or appended", printed)

    # -- B: the checkout loses nothing ----------------------------------
    def test_a_failed_setup_keeps_the_last_output(self):
        with open(self.stage, "w") as fh:  # --stage-dir names a file
            fh.write("not a directory")
        with mock.patch.object(test_suite, "repo_state", lambda: None), mock.patch(
            "sys.stdout"
        ):
            test_suite.run_test(self.vignette, "ex99_demo", self.args())
        self.assertTrue(
            os.path.exists(os.path.join(self.vignette, "output", "old.png"))
        )
        self.assertIn("staging_error", test_suite.read_run_result(self.testing))

    @unittest.skipIf(
        not hasattr(os, "geteuid") or os.geteuid() == 0, "root reads any directory"
    )
    def test_an_unreadable_directory_fails_the_copy_back(self):
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        locked = os.path.join(run_dir, "output", "frames")
        self.write(os.path.join(locked, "f0.png"), "frame")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o755)
        with mock.patch("sys.stdout"):
            problems = test_suite.copy_back(run_dir, self.vignette, snapshot)
        self.assertTrue(problems)
        self.assertTrue(self.runs())  # the stage is kept

    def test_each_copy_back_has_its_own_part_file(self):
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        self.write(os.path.join(run_dir, "output", "new.png"), "new")
        other = (
            os.path.join(self.vignette, "output", "new.png") + test_suite.COPY_SUFFIX
        )
        self.write(other, "another suite's copy")
        with mock.patch("sys.stdout"):
            self.assertEqual(test_suite.copy_back(run_dir, self.vignette, snapshot), [])
        self.assertEqual(open(other).read(), "another suite's copy")
        self.assertEqual(
            open(os.path.join(self.vignette, "output", "new.png")).read(), "new"
        )

    def test_the_logs_are_found_in_the_checkout_afterwards(self):
        def local(test_dir, args, run_dir=None, keep=None):
            log = os.path.join(run_dir, "Testing", "output.log")
            self.write(log, "log")
            payload = {"succeeded": True, "stdout_log": log, "stderr_log": log}
            test_suite.write_run_result_file(os.path.join(run_dir, "Testing"), payload)
            return payload

        class Compared(Exception):
            pass

        with mock.patch.object(test_suite, "run_local_test", local), mock.patch.object(
            test_suite, "baseline_root", side_effect=Compared
        ), mock.patch.object(test_suite, "repo_state", lambda: None), mock.patch(
            "sys.stdout"
        ):
            with self.assertRaises(Compared):
                test_suite.run_test(
                    self.vignette, "ex99_demo", self.args("--no-metrics")
                )
        result = test_suite.read_run_result(self.testing)
        self.assertEqual(result["stdout_log"], os.path.join(self.testing, "output.log"))
        self.assertTrue(os.path.exists(result["stdout_log"]))

    # -- C: stops and timeouts ------------------------------------------
    def test_a_timed_out_srun_run_keeps_its_stage(self):
        def local(test_dir, args, run_dir=None, keep=None):
            # As run_local_test does: what may still write goes into keep.
            left = "the run timed out and srun's ranks are outside its process group"
            keep.append(left)
            return {
                "succeeded": False,
                "timed_out": True,
                "processes_left_running": left,
            }

        class Compared(Exception):
            pass

        with mock.patch.object(test_suite, "run_local_test", local), mock.patch.object(
            test_suite, "copy_back", side_effect=AssertionError("copied back")
        ), mock.patch.object(
            test_suite, "baseline_root", side_effect=Compared
        ), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch(
            "sys.stdout"
        ):
            # Kept, so nothing is compared (CodeRabbit on #267).
            test_suite.run_test(self.vignette, "ex99_demo", self.args("--no-metrics"))
        self.assertTrue(self.runs())
        self.assertIn("srun", test_suite.read_run_result(self.testing)["staging_error"])

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_timeout_under_srun_says_ranks_may_still_write(self):
        testing = os.path.join(self.vignette, "Testing")
        writer = (
            "import json,os,sys; json.dump({'succeeded': False, 'timed_out': True}, "
            "open(sys.argv[1] + '/run_result.json', 'w')); "
            "open(os.environ['VV_LAUNCHER_NOTE'], 'w').write('killed (-9)')"
        )
        args = mock.Mock(launcher="srun", machine="local", test_type="ParaView")
        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: ([sys.executable, "-c", writer, testing], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None):
            payload = test_suite.run_local_test(self.vignette, args)
        self.assertIn("srun", payload["processes_left_running"])

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX signals")
    def test_a_stop_before_the_pid_is_known_still_reaches_the_suite(self):
        for script in JobScriptCleanup.SCRIPTS:
            with self.subTest(script=script):
                _, helper = JobScriptStop().blocks(script)
                out = os.path.join(self.root, script + ".out")
                # The TERM arrives after the suite started and before the
                # script stored its PID: a DEBUG trap sends it just before
                # "SUITE_PID=$!" runs, the window CodeRabbit measured. The
                # suite must be stopped, not left to run out.
                suite = (
                    "suite() { for i in $(seq 30); do sleep 0.1; done; "
                    "echo not-stopped >> OUT; }\n"
                ).replace("OUT", out)
                body = (
                    helper
                    + suite
                    + "set -T\n"
                    + 'trap \'[ "$BASH_COMMAND" = "SUITE_PID=\\$!" ] '
                    + "&& kill -TERM $$' DEBUG\n"
                    + "run_suite suite\n"
                )
                started = time.time()
                done = subprocess.run(
                    ["bash", "-c", body], capture_output=True, text=True, timeout=30
                )
                self.assertEqual(done.returncode, 143)
                self.assertLess(time.time() - started, 2.5)
                self.assertFalse(os.path.exists(out))  # never ran out

    # -- E: scope of the guard and of the environment -------------------
    def test_visit_on_a_workstation_with_srun_needs_no_allocation(self):
        args = argparse.Namespace(
            test_type="VisIt", machine="local", launcher="auto", ranks=1, nodes=1
        )
        with mock.patch(
            "run_tests.find_executable",
            lambda name, env: "/usr/bin/srun" if name == "srun" else None,
        ):
            self.assertIsNone(test_suite.stage_may_leave_this_node(args, {}))
        args.machine = "shaheen"
        self.assertIsNotNone(test_suite.stage_may_leave_this_node(args, {}))

    def test_an_unstaged_run_does_not_inherit_the_stage_write_dir(self):
        seen = os.path.join(self.root, "env")
        cmd = ["bash", "-c", 'echo "${VV_STAGE_WRITE_DIR-unset}" > ' + seen]
        with mock.patch.dict(
            os.environ, {test_suite.STAGE_WRITE_ENV: "/elsewhere"}
        ), mock.patch.object(
            test_suite, "build_run_command", lambda d, a: (cmd, __file__)
        ), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", None
        ), mock.patch(
            "sys.stdout"
        ):
            test_suite.run_local_test(self.vignette, mock.Mock())
        self.assertEqual(open(seen).read().strip(), "unset")


class SecondReviewPreReview(StagingBase):
    """Pre-review of the fixes for CodeRabbit's second review of #267."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    def test_a_run_that_dies_leaves_no_old_result(self):
        for staged in (True, False):
            with self.subTest(staged=staged):
                test_suite.write_run_result_file(
                    self.testing, {"succeeded": True, "note": "stale"}
                )
                run_dir = None
                if staged:
                    run_dir, _ = test_suite.stage_copy(self.vignette, self.stage)
                with mock.patch.object(
                    test_suite,
                    "build_run_command",
                    lambda d, a: (["bash", "-c", "exit 1"], __file__),
                ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None):
                    payload = test_suite.run_local_test(
                        self.vignette, mock.Mock(), run_dir
                    )
                self.assertFalse(payload["succeeded"])
                self.assertNotIn("note", payload)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX signals")
    def test_a_stop_after_the_run_keeps_its_result(self):
        import signal

        def local(test_dir, args, run_dir=None, keep=None):
            log = os.path.join(run_dir, "Testing", "output.log")
            self.write(log, "log")
            payload = {"succeeded": True, "stdout_log": log}
            test_suite.write_run_result_file(os.path.join(run_dir, "Testing"), payload)
            return payload

        real_back = test_suite.copy_back

        def back(*a):
            os.kill(os.getpid(), signal.SIGTERM)  # held until the copy ends
            return real_back(*a)

        stop_handlers(self)
        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView", "--no-metrics"]
        )
        args.stage_dir = self.stage
        with mock.patch.object(test_suite, "run_local_test", local), mock.patch.object(
            test_suite, "copy_back", back
        ), mock.patch.object(test_suite, "repo_state", lambda: None), mock.patch(
            "sys.stdout"
        ):
            with self.assertRaises(SystemExit):
                test_suite.run_test(self.vignette, "ex99_demo", args)
        result = test_suite.read_run_result(self.testing)
        self.assertTrue(result["succeeded"])
        self.assertNotIn("interrupted", result)
        self.assertEqual(result["stdout_log"], os.path.join(self.testing, "output.log"))

    def test_every_local_run_installs_the_stop_handler(self):
        with mock.patch.object(
            test_suite, "install_stop_handlers"
        ) as installed, mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            try:
                test_suite.main([self.root, "--test_type", "NoSuchTool"])
            except SystemExit:
                pass
        installed.assert_called_once_with()

    @unittest.skipUnless(hasattr(os, "fchmod"), "POSIX modes")
    def test_the_result_file_keeps_a_readable_mode(self):
        with mock.patch.object(test_suite, "_UMASK", 0o022):
            test_suite.write_run_result_file(self.testing, {"succeeded": True})
        mode = os.stat(os.path.join(self.testing, test_suite.RUN_RESULT_FILENAME))
        self.assertEqual(mode.st_mode & 0o777, 0o644)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_stop_during_the_timeout_clean_up_keeps_the_stage(self):
        testing = self.testing
        writer = (
            "import json,sys; json.dump({'succeeded': False, 'timed_out': True}, "
            "open(sys.argv[1] + '/run_result.json', 'w'))"
        )
        args = mock.Mock(launcher="auto", machine="local", test_type="ParaView")
        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: ([sys.executable, "-c", writer, testing], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None), mock.patch.object(
            test_suite, "_group_gone", lambda *a: False
        ), mock.patch.object(
            test_suite, "stop_process_group", side_effect=SystemExit(143)
        ):
            with self.assertRaises(SystemExit) as stopped:
                test_suite.run_local_test(self.vignette, args)
        self.assertTrue(getattr(stopped.exception, test_suite.LEFT_RUNNING, None))

    def test_repeat_restores_a_result_held_in_memory(self):
        key = os.path.realpath(self.testing)
        test_suite.UNWRITTEN_RESULTS[key] = {"succeeded": False, "staging_error": "q"}
        snapshot = test_suite.snapshot_gate_files(self.testing)
        test_suite.write_run_result_file(self.testing, {"succeeded": True})  # pass 2
        test_suite.restore_gate_files(self.testing, snapshot)
        self.assertEqual(test_suite.read_run_result(self.testing)["staging_error"], "q")


class SecondReviewCodeReview(StagingBase):
    """/code-review of the second-review fixes of #267."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    def test_a_missing_runner_is_never_judged_by_the_last_result(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": True})
        missing = os.path.join(self.root, "no", "run_tests.py")
        with mock.patch.object(
            test_suite, "build_run_command", lambda d, a: (["true"], missing)
        ), mock.patch("sys.stdout"):
            test_suite.run_local_test(self.vignette, mock.Mock())
        result = test_suite.read_run_result(self.testing)
        self.assertEqual(result["returncode"], 127)
        self.assertFalse(result["succeeded"])

    def test_a_runner_that_dies_leaves_why_in_the_result(self):
        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", "exit 137"], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None):
            test_suite.run_local_test(self.vignette, mock.Mock())
        result = test_suite.read_run_result(self.testing)
        self.assertEqual(result["returncode"], 137)
        self.assertIn("wrote no", result["error"])

    def test_a_harness_error_is_not_called_a_stop(self):
        def broken(*a, **k):
            raise TypeError("bug")

        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView"]
        )
        args.stage_dir = None
        with mock.patch.object(test_suite, "run_local_test", broken), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch("sys.stdout"):
            with self.assertRaises(TypeError):
                test_suite.run_test(self.vignette, "ex99_demo", args)
        result = test_suite.read_run_result(self.testing)
        self.assertNotIn("interrupted", result)
        self.assertIn("TypeError", result["suite_error"])
        self.assertIsNotNone(test_suite.suite_failure(result))


class SecondReviewPreReviewTwo(StagingBase):
    """Second pre-review of the fixes for CodeRabbit's second review of #267."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    def args(self, staged=True):
        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView", "--no-metrics"]
        )
        args.stage_dir = self.stage if staged else None
        return args

    def test_the_checkout_holds_no_old_result_while_copying_back(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": True, "n": "old"})
        seen = {}
        real_back = test_suite.copy_back

        def back(run_dir, test_dir, snapshot):
            seen["during"] = test_suite.read_run_result(self.testing)
            return real_back(run_dir, test_dir, snapshot)

        class Compared(Exception):
            pass

        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", "exit 137"], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None), mock.patch.object(
            test_suite, "copy_back", back
        ), mock.patch.object(
            test_suite, "baseline_root", side_effect=Compared
        ), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch(
            "sys.stdout"
        ):
            with self.assertRaises(Compared):
                test_suite.run_test(self.vignette, "ex99_demo", self.args())
        self.assertNotEqual((seen["during"] or {}).get("n"), "old")
        self.assertEqual(test_suite.read_run_result(self.testing)["returncode"], 137)

    def test_a_result_held_from_an_earlier_pass_is_forgotten_at_the_start(self):
        key = os.path.realpath(self.testing)
        test_suite.UNWRITTEN_RESULTS[key] = {"succeeded": False, "error": "pass 1"}

        def local(test_dir, args, run_dir=None, keep=None):
            # As run_tests.py does: its own file, not the suite's writer.
            payload = {"succeeded": True}
            with open(
                os.path.join(run_dir or test_dir, "Testing", "run_result.json"), "w"
            ) as fh:
                json.dump(payload, fh)
            return payload

        class Compared(Exception):
            pass

        with mock.patch.object(test_suite, "run_local_test", local), mock.patch.object(
            test_suite, "baseline_root", side_effect=Compared
        ), mock.patch.object(test_suite, "repo_state", lambda: None), mock.patch(
            "sys.stdout"
        ):
            with self.assertRaises(Compared):
                test_suite.run_test(self.vignette, "ex99_demo", self.args(staged=False))
        self.assertTrue(test_suite.read_run_result(self.testing)["succeeded"])

    def test_a_result_that_cannot_be_removed_does_not_stop_the_suite(self):
        os.makedirs(os.path.join(self.testing, test_suite.RUN_RESULT_FILENAME, "x"))
        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", "exit 1"], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None), mock.patch(
            "sys.stdout"
        ):
            payload = test_suite.run_local_test(self.vignette, mock.Mock())
        self.assertFalse(payload["succeeded"])

    def test_a_suite_error_is_never_excused(self):
        self.assertIsNotNone(test_suite.suite_failure({"suite_error": "TypeError: x"}))

    def test_stops_are_held_before_the_environment_is_restored(self):
        entered = []
        real = test_suite._stops_held

        @contextlib.contextmanager
        def held():
            entered.append(os.environ.get(test_suite.STAGE_WRITE_ENV))
            with real():
                yield

        args = mock.Mock(stage_dir=self.stage)
        with mock.patch.object(test_suite, "_stops_held", held), mock.patch(
            "sys.stdout"
        ):
            with test_suite.staged_run(self.vignette, args, []) as run_dir:
                pass
        self.assertEqual(entered, [os.path.join(run_dir, "Testing")])


class SecondReviewPreReviewThree(StagingBase):
    """Third pre-review of the fixes for CodeRabbit's second review of #267."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    @unittest.skipIf(
        not hasattr(os, "geteuid") or os.geteuid() == 0, "root writes anywhere"
    )
    def test_an_old_result_that_cannot_be_removed_is_not_this_runs(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": True, "n": "old"})
        os.chmod(self.testing, 0o555)
        self.addCleanup(os.chmod, self.testing, 0o755)
        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", "exit 1"], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None), mock.patch(
            "sys.stdout"
        ):
            payload = test_suite.run_local_test(self.vignette, mock.Mock())
        self.assertFalse(payload["succeeded"])
        self.assertNotIn("n", payload)
        self.assertFalse(test_suite.read_run_result(self.testing)["succeeded"])

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX signals")
    def test_an_ignored_sigint_does_not_swallow_a_held_sigterm(self):
        import signal

        got = []
        old = {n: signal.getsignal(n) for n in (signal.SIGINT, signal.SIGTERM)}
        for n, h in old.items():
            self.addCleanup(signal.signal, n, h)
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # as under "&" in a job script
        signal.signal(signal.SIGTERM, lambda signum, frame: got.append(signum))
        with test_suite._stops_held():
            os.kill(os.getpid(), signal.SIGINT)
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.05)
        time.sleep(0.05)
        self.assertEqual(got, [signal.SIGTERM])


class SecondReviewCodeReviewTwo(StagingBase):
    """/code-review of the third pre-review fixes of #267."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    def test_a_suite_error_under_a_stop_is_kept(self):
        def broken(*a, **k):
            try:
                raise TypeError("bug")
            finally:
                raise SystemExit(143)

        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView"]
        )
        args.stage_dir = None
        with mock.patch.object(test_suite, "run_local_test", broken), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch("sys.stdout"):
            with self.assertRaises(SystemExit):
                test_suite.run_test(self.vignette, "ex99_demo", args)
        result = test_suite.read_run_result(self.testing)
        self.assertIn("interrupted", result)
        self.assertIn("TypeError", result.get("suite_error", ""))

    def test_a_handler_set_outside_python_is_left_alone(self):
        import signal

        real = signal.getsignal

        def getsignal(n):
            return None if n == signal.SIGINT else real(n)

        with mock.patch.object(signal, "getsignal", getsignal):
            with test_suite._stops_held():
                pass


class ThirdReview(StagingBase):
    """CodeRabbit's review of 12bb30ab (#267), by class: a state not known
    to be safe is unsafe."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    def runner(self, script):
        return mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", script], __file__),
        )

    # -- the suite's own verdicts are failures of the suite ----------------
    def test_a_runner_that_exits_0_without_a_verdict_fails(self):
        with self.runner("exit 0"), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", None
        ):
            payload = test_suite.run_local_test(self.vignette, mock.Mock())
        self.assertFalse(payload["succeeded"])
        self.assertEqual(payload["returncode"], 0)
        self.assertIsNotNone(test_suite.suite_failure(payload))

    def test_a_missing_runner_is_a_suite_failure(self):
        missing = os.path.join(self.root, "no", "run_tests.py")
        with mock.patch.object(
            test_suite, "build_run_command", lambda d, a: (["true"], missing)
        ), mock.patch("sys.stdout"):
            payload = test_suite.run_local_test(self.vignette, mock.Mock())
        self.assertIsNotNone(test_suite.suite_failure(payload))

    # -- retention: unsafe until shown safe ---------------------------------
    def test_a_second_stop_during_the_shutdown_keeps_the_stage(self):
        class Proc:
            pid = 424242

            def wait(self):
                raise KeyboardInterrupt

        def stop(process, **_):
            raise KeyboardInterrupt  # the second Ctrl-C, in the grace period

        keep = []
        with self.runner("true"), mock.patch.object(
            test_suite.subprocess, "Popen", lambda *a, **k: Proc()
        ), mock.patch.object(test_suite, "stop_process_group", stop), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", None
        ):
            with self.assertRaises(KeyboardInterrupt):
                test_suite.run_local_test(
                    self.vignette, mock.Mock(), run_dir=self.vignette, keep=keep
                )
        self.assertTrue(keep)

    def timed_out(self):
        result = os.path.join(self.testing, "run_result.json")
        return self.runner(
            'echo \'{"succeeded": false, "timed_out": true}\' > '
            + result
            + '; printf "killed (-9)" > "$VV_LAUNCHER_NOTE"'
        )

    def test_a_timed_out_srun_run_is_kept_before_it_returns(self):
        keep = []
        with self.timed_out(), mock.patch.object(
            test_suite, "ranks_outside_group", lambda a: True
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None):
            test_suite.run_local_test(
                self.vignette, mock.Mock(), run_dir=self.vignette, keep=keep
            )
        self.assertEqual(len(keep), 1)
        self.assertIn("srun", keep[0])

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_stop_while_a_timed_out_run_is_cleaned_up_keeps_the_stage(self):
        def gone(*a):
            raise SystemExit(143)

        keep = []
        with self.timed_out(), mock.patch.object(
            test_suite, "_group_gone", gone
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None):
            with self.assertRaises(SystemExit):
                test_suite.run_local_test(
                    self.vignette, mock.Mock(), run_dir=self.vignette, keep=keep
                )
        self.assertTrue(keep)

    def test_a_clean_run_leaves_nothing_to_keep(self):
        keep = []
        result = os.path.join(self.testing, "run_result.json")
        with self.runner(
            "echo '{\"succeeded\": true}' > "
            + result
            + '; printf "ended by itself" > "$VV_LAUNCHER_NOTE"'
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None):
            test_suite.run_local_test(
                self.vignette, mock.Mock(), run_dir=self.vignette, keep=keep
            )
        self.assertEqual(keep, [])

    # -- where the run goes: the runner's own launcher choice ---------------
    def pv(self, launcher="auto", ranks=1, nodes=1):
        return argparse.Namespace(
            test_type="ParaView",
            machine="local",
            launcher=launcher,
            ranks=ranks,
            nodes=nodes,
        )

    def test_mpirun_on_a_multi_node_job_may_leave_the_stage(self):
        leave = test_suite.stage_may_leave_this_node
        two = {"SLURMD_NODENAME": "nid1", "SLURM_JOB_NUM_NODES": "2"}
        one = {"SLURMD_NODENAME": "nid1", "SLURM_JOB_NUM_NODES": "1"}
        self.assertTrue(leave(self.pv("mpirun", ranks=2), two))
        self.assertTrue(leave(self.pv("mpirun", ranks=2, nodes=2), {}))
        self.assertIsNone(leave(self.pv("mpirun", ranks=2), one))
        self.assertIsNone(leave(self.pv("mpirun", ranks=2), {}))  # a workstation
        self.assertIsNone(leave(self.pv("mpirun", ranks=1), two))  # runs directly

    def test_auto_on_a_gpu_node_runs_pvbatch_directly(self):
        import run_tests

        with mock.patch.object(
            run_tests.shutil,
            "which",
            lambda n: "/usr/bin/srun" if n == "srun" else None,
        ), mock.patch.dict(
            os.environ, {"MPI_EXEC_PATH": "", "SRUN_PATH": ""}
        ), mock.patch.object(
            run_tests, "is_ppn_node", lambda: True
        ), mock.patch.object(
            run_tests, "is_gpu_available", lambda: True
        ):
            self.assertIsNone(test_suite.stage_may_leave_this_node(self.pv(), {}))
            self.assertTrue(test_suite.stage_may_leave_this_node(self.pv(ranks=2), {}))

    # -- a staging failure is compared, blessed and recorded by nothing -----
    def test_a_failed_copy_back_leaves_no_old_comparison(self):
        old = os.path.join(self.testing, test_suite.IMAGE_RESULTS_FILENAME)
        self.write(old, "{}")
        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView", "--no-metrics"]
        )
        args.stage_dir = self.stage
        with mock.patch.object(
            test_suite, "run_local_test", lambda *a, **k: {"succeeded": True}
        ), mock.patch.object(
            test_suite, "copy_back", lambda *a: ["disk full"]
        ), mock.patch.object(
            test_suite, "baseline_root", side_effect=AssertionError("compared")
        ), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch(
            "sys.stdout"
        ):
            test_suite.run_test(self.vignette, "ex99_demo", args)
        self.assertFalse(os.path.exists(old))

    def test_generate_metrics_does_not_bless_a_saved_staging_failure(self):
        class Blessed(Exception):
            pass

        class Compared(Exception):
            pass

        test_suite.write_run_result_file(
            self.testing, {"succeeded": False, "staging_error": "disk full"}
        )
        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView", "--generate-metrics", "--bless"]
        )
        with mock.patch.object(
            test_suite, "bless_test", side_effect=Blessed
        ), mock.patch.object(
            test_suite, "baseline_root", side_effect=Compared
        ), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch(
            "sys.stdout"
        ):
            with self.assertRaises(Compared):
                test_suite.run_test(self.vignette, "ex99_demo", args)

    # -- descriptors --------------------------------------------------------
    @unittest.skipUnless(hasattr(os, "fchmod"), "POSIX modes")
    def test_a_failed_mode_change_closes_the_part_file(self):
        made = []
        real = tempfile.mkstemp

        def mkstemp(*a, **k):
            fd, path = real(*a, **k)
            made.append(fd)
            return fd, path

        def fchmod(fd, mode):
            raise OSError(1, "Operation not permitted")

        with mock.patch.object(
            test_suite.tempfile, "mkstemp", mkstemp
        ), mock.patch.object(test_suite.os, "fchmod", fchmod), mock.patch("sys.stdout"):
            test_suite.write_run_result_file(self.testing, {"succeeded": True})
        with self.assertRaises(OSError):
            os.fstat(made[0])


class ThirdReviewPreReview(StagingBase):
    """Pre-review of the fixes for CodeRabbit's third review of #267."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_runner_that_exits_before_its_child_does_not_end_the_run(self):
        pidfile = os.path.join(self.root, "child.pid")
        script = "sleep 30 & echo $! > {0}; exit 1".format(pidfile)
        keep = []
        with mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", script], __file__),
        ), mock.patch.object(test_suite, "BASELINE_REF_ROOT", None), mock.patch(
            "sys.stdout"
        ):
            test_suite.run_local_test(
                self.vignette, mock.Mock(), run_dir=self.vignette, keep=keep
            )
        with open(pidfile) as fh:
            child = int(fh.read())
        self.addCleanup(lambda: _kill_quietly(child))

        def alive():
            try:
                with open("/proc/{0}/stat".format(child)) as fh:
                    return fh.read().split(") ")[1][0] != "Z"
            except OSError:
                try:
                    os.kill(child, 0)
                except OSError:
                    return False
                return not os.path.isdir("/proc")

        deadline = time.time() + 3
        while alive() and time.time() < deadline:
            time.sleep(0.05)
        # What the runner left behind is stopped before the run is called over.
        self.assertFalse(alive())
        self.assertNotIn(test_suite.UNSETTLED, keep)

    def test_mpirun_from_a_salloc_shell_may_leave_the_stage(self):
        args = argparse.Namespace(
            test_type="ParaView", machine="local", launcher="mpirun", ranks=4, nodes=1
        )
        env = {"SLURM_JOB_ID": "5", "SLURM_JOB_NUM_NODES": "1"}
        self.assertTrue(test_suite.stage_may_leave_this_node(args, env))

    def test_a_parallel_local_visit_engine_on_a_multi_node_job_may_leave(self):
        args = argparse.Namespace(
            test_type="VisIt", machine="local", launcher="auto", ranks=4, nodes=1
        )
        env = {"SLURMD_NODENAME": "n1", "SLURM_JOB_NUM_NODES": "4"}
        self.assertTrue(test_suite.stage_may_leave_this_node(args, env))
        args.ranks = 1
        self.assertIsNone(test_suite.stage_may_leave_this_node(args, env))


class ThirdPreReview(StagingBase):
    """Third pre-review of #267 (28 Dec 2026), by class."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(lambda: getattr(test_suite, "UNWRITTEN_RESULTS", {}).clear())

    def args(self, *extra):
        args = test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView"] + list(extra)
        )
        if "--stage-dir" not in extra:
            args.stage_dir = None
        return args

    def runner(self, script):
        return mock.patch.object(
            test_suite,
            "build_run_command",
            lambda d, a: (["bash", "-c", script], __file__),
        )

    def local(self, script, args=None, keep=None, checkout=None):
        """run_local_test on the vignette; staged from `checkout` when given."""
        with self.runner(script), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", None
        ), mock.patch("sys.stdout"):
            return test_suite.run_local_test(
                checkout or self.vignette,
                args or mock.Mock(),
                run_dir=self.vignette,
                keep=keep,
            )

    def writes(self, result, then="true"):
        path = os.path.join(self.testing, "run_result.json")
        return "echo '{0}' > {1}; {2}".format(json.dumps(result), path, then)

    # -- only a whole run is blessed ----------------------------------------
    def test_only_output_a_finished_run_vouches_for_is_blessed(self):
        for result, blessed in (
            (None, False),
            ({"succeeded": False, "timed_out": True}, False),
            ({"succeeded": True, "skipped": True}, False),
            ({"succeeded": True}, False),  # nothing says it reached its end
            ({"succeeded": True, "vignette_status": "ok"}, True),
            # Its own check failed: new baselines are for that.
            ({"succeeded": False, "returncode": 1, "vignette_status": "failed"}, True),
            # A crash, no launch, ctx.abort(), VisIt without its results file.
            ({"succeeded": False, "returncode": -11}, False),
            ({"succeeded": False, "returncode": 127, "error": "no pvbatch"}, False),
            ({"succeeded": False, "returncode": 2, "vignette_status": "error"}, False),
            ({"succeeded": False, "returncode": 250}, False),
        ):
            with self.subTest(result=result):
                test_suite.forget_run_result(self.testing)
                if result is not None:
                    test_suite.write_run_result_file(self.testing, result)
                with mock.patch.object(test_suite, "bless_test") as bless:
                    with mock.patch("sys.stdout"):
                        test_suite.run_test(
                            self.vignette,
                            "ex99_demo",
                            self.args("--generate-metrics", "--bless"),
                        )
                self.assertEqual(bless.called, blessed)

    def test_output_newer_than_the_saved_result_is_not_blessed(self):
        # CodeRabbit on #267: a submitted job writes output but no result, so
        # an earlier run's pass let --generate-metrics --bless record a job
        # that was still running.
        image = os.path.join(self.vignette, "output", "a.png")
        nested = os.path.join(self.vignette, "output", "frames", "b.png")
        numbers = os.path.join(
            self.testing,
            test_suite.vignette_script_name(self.vignette) + "_results.json",
        )
        saved = os.path.join(self.testing, "run_result.json")

        def bless():
            with mock.patch.object(test_suite, "bless_test") as recorded:
                with mock.patch("sys.stdout"):
                    test_suite.run_test(
                        self.vignette,
                        "ex99_demo",
                        self.args("--generate-metrics", "--bless"),
                    )
            return recorded.called

        ended = time.time_ns() + 60 * 10**9  # after the fixture's own files
        for newer in (None, image, nested, numbers):
            with self.subTest(newer=newer):
                for path in (image, nested, numbers):
                    self.write(path, "{}")
                test_suite.write_run_result_file(
                    self.testing, {"succeeded": True, "vignette_status": "ok"}
                )
                for path in (image, nested, numbers):
                    os.utime(path, ns=(ended, ended))
                os.utime(saved, ns=(ended, ended))
                self.assertTrue(bless())  # the run's own output
                if newer:
                    os.utime(newer, ns=(ended + 10**6, ended + 10**6))
                    self.assertFalse(bless())

    def test_an_earlier_pass_does_not_vouch_for_a_crashed_ones_output(self):
        # Pre-review of #267: --repeat puts the first failed pass's result
        # back beside the last pass's output.
        finished = {"succeeded": False, "vignette_status": "failed", "pass": 1}
        image = os.path.join(self.vignette, "output", "a.png")
        summary = mock.patch.object(test_suite, "create_summary_report")
        for last, blessed in (
            ({"succeeded": False, "returncode": -11}, False),
            ({"succeeded": False, "timed_out": True}, False),
            (dict(finished, staging_error="disk full"), False),
            # Every pass finished and the images changed: that is what a
            # bless is for.
            (dict(finished, **{"pass": 2}), True),
        ):
            passes = [finished, last]

            def run(test_dir, dir_name, args):
                self.write(image, "from pass %d" % args.repeat_index)
                self.write(os.path.join(self.testing, "ex99_demo_results.json"), "{}")
                test_suite.write_run_result_file(
                    self.testing, passes[args.repeat_index - 1]
                )

            argv = [self.repo, "--test_type", "ParaView", "--test_number", "1"]
            argv += ["--no-metrics", "--skip-preflight", "--repeat", "2"]
            with self.subTest(last=last), mock.patch.object(
                test_suite, "run_test", run
            ), summary, mock.patch.object(
                test_suite, "check_failure", lambda *a: True
            ), mock.patch.object(
                test_suite, "FAILED_PASSES", {}
            ), mock.patch.object(
                test_suite, "LOCAL_RUN", False
            ), mock.patch(
                "sys.stdout"
            ):
                self.assertEqual(test_suite.main(argv), 13)
            with self.subTest(last=last):
                # The summary still reports the first failed pass ...
                saved = test_suite.read_run_result(self.testing)
                self.assertEqual(saved["pass"], 1)
                # ... and the output on disk is the last one's.
                with mock.patch.object(
                    test_suite, "bless_test"
                ) as recorded, mock.patch("sys.stdout"):
                    test_suite.run_test(
                        self.vignette,
                        "ex99_demo",
                        self.args("--generate-metrics", "--bless"),
                    )
                self.assertEqual(recorded.called, blessed)

    def test_a_restored_result_keeps_the_last_passs_time(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": False})
        first = test_suite.snapshot_gate_files(self.testing)
        saved = os.path.join(self.testing, "run_result.json")
        os.utime(saved, ns=(10**18, 10**18))
        test_suite.restore_gate_files(self.testing, first)
        self.assertEqual(os.stat(saved).st_mtime_ns, 10**18)
        with mock.patch.object(
            test_suite.os, "utime", side_effect=PermissionError(1, "not the owner")
        ):  # a shared clone: the summary is still to come
            test_suite.restore_gate_files(self.testing, first)

    def test_a_refused_submission_keeps_the_results_time(self):
        # /code-review: put back with the time of now, it vouched for output
        # that another run had written since.
        test_suite.write_run_result_file(
            self.testing, {"succeeded": True, "vignette_status": "ok"}
        )
        saved = os.path.join(self.testing, "run_result.json")
        os.utime(saved, ns=(10**18, 10**18))
        # Older than the result, or the message could name it: files are
        # listed in the disk's order.
        old = os.path.join(self.vignette, "output", "old.png")
        os.utime(old, ns=(10**17, 10**17))
        self.write(os.path.join(self.vignette, "output", "a.png"), "a job's")
        with mock.patch.object(
            test_suite, "submit_cluster_test", return_value=None
        ), mock.patch.object(test_suite, "NOT_SUBMITTED", []), mock.patch("sys.stdout"):
            test_suite.run_test(self.vignette, "ex99_demo", self.args("--submit"))
        self.assertEqual(test_suite.read_run_result(self.testing)["succeeded"], True)
        self.assertEqual(os.stat(saved).st_mtime_ns, 10**18)
        self.assertIn("a.png", test_suite.newer_than_result(self.vignette))

    def test_a_plain_bless_does_not_ask_the_times(self):
        # Its own run just ended; only --generate-metrics reads an old result.
        with mock.patch.object(
            test_suite,
            "run_local_test",
            lambda *a, **k: {"succeeded": True, "vignette_status": "ok"},
        ), mock.patch.object(
            test_suite, "newer_than_result", return_value="x"
        ) as asked, mock.patch.object(
            test_suite, "bless_test"
        ) as recorded, mock.patch(
            "sys.stdout"
        ):
            test_suite.run_test(
                self.vignette,
                "ex99_demo",
                self.args("--bless", "--no-metrics"),
            )
        self.assertTrue(recorded.called)
        self.assertFalse(asked.called)

    def test_output_that_cannot_be_listed_is_not_blessed(self):
        os.makedirs(os.path.join(self.vignette, "output"), exist_ok=True)
        test_suite.write_run_result_file(
            self.testing, {"succeeded": True, "vignette_status": "ok"}
        )
        self.assertIsNone(test_suite.newer_than_result(self.vignette))
        with mock.patch.object(
            test_suite.os, "scandir", side_effect=PermissionError(13, "denied")
        ):
            self.assertIn("cannot tell", test_suite.newer_than_result(self.vignette))

    def copy_back_with(self, result, broken=None):
        """Copy a run back; the names in the order they arrived."""
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        for i in range(3):
            self.write(os.path.join(run_dir, "output", "f%d.png" % i), "new")
        self.write(os.path.join(run_dir, "Testing", "z_results.json"), "{}")
        self.write(os.path.join(run_dir, "Testing", "run_result.json"), result)
        order, real = [], os.replace

        def replace(src, dst):
            name = os.path.basename(dst)
            if name == broken:
                raise OSError(122, "Disk quota exceeded")
            order.append(name)
            real(src, dst)

        with mock.patch.object(test_suite.os, "replace", replace):
            with mock.patch("sys.stdout"):
                problems = test_suite.copy_back(run_dir, self.vignette, snapshot)
        return order, problems

    def test_the_verdict_comes_back_last(self):
        order, problems = self.copy_back_with('{"succeeded": true}')
        self.assertEqual(problems, [])
        self.assertEqual(order[-1], "run_result.json")
        self.assertEqual(len(order), 5)

    def test_no_verdict_comes_back_beside_missing_files(self):
        order, problems = self.copy_back_with('{"succeeded": true}', broken="f1.png")
        self.assertTrue(problems)
        self.assertNotIn("run_result.json", order)
        self.assertIsNone(test_suite.read_run_result(self.testing))

    # -- ranks a launcher started outside the group -------------------------
    def ns(self, launcher="mpirun"):
        return argparse.Namespace(
            test_type="ParaView",
            machine="local",
            launcher=launcher,
            ranks=2,
            nodes=1,
        )

    def test_a_stage_goes_only_on_word_that_the_launcher_ended(self):
        note = 'printf "{0}" > "$VV_LAUNCHER_NOTE"'
        for launcher in ("srun", "mpirun", "none"):
            for said, safe in (
                ("ended by itself", True),
                ("killed (-9)", False),
                ("killed (-11)", False),
                ("told to stop 2 times", False),
                ("running", False),  # the runner died first
                ("", False),  # the note could not be written
                (None, False),  # it never said
            ):
                with self.subTest(launcher=launcher, said=said):
                    then = "true" if said is None else note.format(said)
                    keep = []
                    self.local(
                        self.writes({"succeeded": False}, then),
                        self.ns(launcher),
                        keep,
                    )
                    self.assertEqual(not keep, safe or launcher == "none", keep)
        self.assertFalse([n for n in os.listdir(self.testing) if "launcher" in n])

    def stop_while(self, script, args, when):
        """Run `script` as the runner, SIGTERM the suite once `when` exists;
        return what may still write."""
        import threading

        signal = self.restore_signals()
        test_suite.install_stop_handlers()

        def stop():
            for _ in range(600):
                if os.path.exists(when):
                    break
                time.sleep(0.05)
            os.kill(os.getpid(), signal.SIGTERM)

        threading.Thread(target=stop, daemon=True).start()
        with self.assertRaises(SystemExit) as stopped:
            self.local(script, args)
        return getattr(stopped.exception, test_suite.LEFT_RUNNING, None)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_stop_goes_by_the_same_word(self):
        # The launcher had been killed at the timeout and the runner was still
        # waiting for sacct: the stage was removed with ranks writing.
        up = os.path.join(self.root, "up")
        for said, kept in (("killed (-9)", True), ("ended by itself", False)):
            with self.subTest(said=said):
                if os.path.exists(up):
                    os.remove(up)
                left = self.stop_while(
                    'printf "{0}" > "$VV_LAUNCHER_NOTE"; touch {1}; sleep 60'.format(
                        said, up
                    ),
                    self.ns(),
                    up,
                )
                self.assertEqual(bool(left), kept, left)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_stop_while_leftovers_are_stopped_remembers_the_sigkill(self):
        # The first clean-up was cut short after its SIGKILL; the second found
        # the group gone and called it a clean end.
        calls = []

        def stop(process, **_):
            calls.append(1)
            if len(calls) == 1:
                raise SystemExit(143)
            return True

        with mock.patch.object(
            test_suite, "_group_gone", lambda *a: False
        ), mock.patch.object(test_suite, "stop_process_group", stop):
            with self.assertRaises(SystemExit) as stopped:
                self.local(self.writes({"succeeded": True}), self.ns("none"))
        self.assertIn("SIGKILL", getattr(stopped.exception, test_suite.LEFT_RUNNING))

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_waiting_for_leftovers_is_neither_timed_nor_busy(self):
        up = os.path.join(self.root, "up")
        script = self.writes(
            {"succeeded": True},
            "(trap 'sleep 1; exit' TERM; touch {0}; while :; do sleep 0.1; done) & "
            "while [ ! -e {0} ]; do sleep 0.05; done".format(up),
        )
        busy = time.process_time()
        result = self.local(script, self.ns("none"))
        waited = time.time() - result["runner_ended_at"]
        self.assertGreater(waited, 0.9)
        self.assertLess(time.process_time() - busy, waited / 2)

    # -- the runner's word ---------------------------------------------------
    def noted(self, command, timeout=60):
        note = os.path.join(self.root, "note")
        with mock.patch.dict(os.environ, {"VV_LAUNCHER_NOTE": note}):
            payload = self.execute(command, timeout)
        with open(note) as handle:
            return handle.read(), payload

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_the_runner_says_how_its_launcher_ended(self):
        import run_tests

        self.assertEqual(self.noted(["true"])[0], run_tests.LAUNCHER_OVER)
        self.assertEqual(self.noted(["false"])[0], run_tests.LAUNCHER_OVER)
        self.assertEqual(self.noted(["/no/such"])[0], run_tests.LAUNCHER_OVER)
        said, _ = self.noted(["bash", "-c", "kill -SEGV $$"])
        self.assertIn("killed", said)
        # Timed out: told once, it ended by itself.
        said, payload = self.noted(
            ["bash", "-c", "trap 'exit 1' TERM; while :; do sleep 0.1; done"], 1
        )
        self.assertTrue(payload["timed_out"])
        self.assertEqual(said, run_tests.LAUNCHER_OVER)
        with mock.patch.object(run_tests, "TERMINATE_GRACE", 0.3):
            said, _ = self.noted(["bash", "-c", "trap '' TERM; exec sleep 60"], 1)
        self.assertIn("killed", said)

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_launcher_told_twice_is_not_trusted(self):
        # A real mpirun told twice exits 1 at once and leaves its ranks.
        import run_tests

        self.assertEqual(run_tests.launcher_state(1, 1), run_tests.LAUNCHER_OVER)
        self.assertIn("2 times", run_tests.launcher_state(1, 2))
        self.assertIn("killed", run_tests.launcher_state(None, 0))

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_the_runner_outlives_the_stop_until_its_launcher_ended(self):
        note, up = os.path.join(self.root, "note"), os.path.join(self.root, "up")
        code = (
            "import os, sys; sys.path.insert(0, {0!r}); import run_tests\n"
            "run_tests.storage_probe.probe = lambda *a, **k: {{}}\n"
            "run_tests.storage_probe.describe = lambda p: ''\n"
            "run_tests._execute(['bash', '-c', \"trap 'sleep 0.5; exit 0' TERM; "
            'touch {1}; while :; do sleep 0.1; done"], {2!r}, '
            "dict(os.environ), 60)\n"
        ).format(HERE, up, self.testing)
        for signals, said in ((1, "ended by itself"), (2, "told to stop 2 times")):
            with self.subTest(signals=signals):
                if os.path.exists(up):
                    os.remove(up)
                proc = subprocess.Popen(
                    [sys.executable, "-c", code],
                    env=dict(
                        os.environ, VV_LAUNCHER_NOTE=note, VV_NO_NODE_TELEMETRY="1"
                    ),
                    stdout=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self.addCleanup(lambda p=proc: p.poll() is None and p.kill())
                for _ in range(600):
                    if os.path.exists(up):
                        break
                    time.sleep(0.05)
                for _ in range(signals):
                    test_suite._signal_group(proc.pid, 15)
                    time.sleep(0.15)
                self.assertEqual(proc.wait(timeout=30), -15)  # it still stops
                with open(note) as handle:
                    self.assertEqual(handle.read(), said)
                self.assertIsNone(test_suite.read_run_result(self.testing))

    @unittest.skipUnless(os.path.isdir("/proc/self"), "/proc")
    def test_a_rank_that_is_still_there_keeps_the_stage(self):
        # mpirun told to stop twice, once by a signal the runner never saw,
        # "ended by itself" and left its ranks writing; so did an engine's
        # mpirun that was killed under a visit that ended normally.
        pid = os.path.join(self.root, "pid")
        daemon = os.path.join(self.root, "dbus-daemon")
        # A script, whose process carries its name. Not a renamed copy of sleep:
        # on Ubuntu 26.04 that is one program for all of coreutils, which picks
        # the tool by its name and refused this one (CI, 28 Dec 2026).
        with open(daemon, "w") as handle:
            handle.write("#!{0}\n".format(sys.executable))
            handle.write("import sys, time\ntime.sleep(float(sys.argv[1]))\n")
        os.chmod(daemon, 0o755)
        checkout = os.path.join(self.root, "checkout", "ex99_demo")
        for launcher, program, seconds, wait, staged, kept in (
            ("mpirun", "sleep", 60, 0.5, True, True),
            # An engine told to close, still going when visit has returned.
            ("mpirun", "sleep", 4, test_suite.RANKS_END_WAIT, True, False),
            ("none", "sleep", 0.5, 0.5, True, False),
            # A session helper that VisIt's GUI left is no writer.
            ("mpirun", daemon, 60, test_suite.RANKS_END_WAIT, True, False),
            # Not staged: nothing goes after the run, so nothing waits for it.
            ("mpirun", "sleep", 60, test_suite.RANKS_END_WAIT, False, False),
        ):
            with self.subTest(
                launcher=launcher, program=program, seconds=seconds, staged=staged
            ), mock.patch.object(test_suite, "RANKS_END_WAIT", wait):
                keep = []
                script = (
                    "rm -f {1}; setsid sh -c 'echo $$ > {1}; exec {2} {0}' & "
                    "while [ ! -s {1} ]; do sleep 0.05; done; "
                    'printf "ended by itself" > "$VV_LAUNCHER_NOTE"'
                ).format(seconds, pid, program)
                began = time.time()
                try:
                    self.local(
                        self.writes({"succeeded": True}, script),
                        self.ns(launcher),
                        keep,
                        checkout if staged else None,
                    )
                finally:
                    with open(pid) as handle:
                        rank = int(handle.read())
                    self.assertGreater(rank, 1)
                    if seconds == 60:
                        os.kill(rank, 9)
                self.assertLess(time.time() - began, 20)
                self.assertEqual(bool(keep), kept, keep)
                if kept:  # the message names it
                    self.assertIn("{0} (sleep)".format(rank), keep[0])

    @unittest.skipUnless(os.path.isdir("/proc/self"), "/proc")
    def test_only_this_runs_processes_are_its_own(self):
        note = os.path.join(self.root, "stage-a", "run_result.json.launcher")
        started = []
        for path in (note, note.replace("stage-a", "stage-b")):
            started.append(
                subprocess.Popen(
                    ["sleep", "30"], env=dict(os.environ, VV_LAUNCHER_NOTE=path)
                )
            )
            self.addCleanup(started[-1].wait)
            self.addCleanup(started[-1].kill)
        for _ in range(100):  # until both have exec'd
            found = test_suite._processes_of_run(note)
            if "sleep" in found.values():
                break
            time.sleep(0.05)
        self.assertEqual(found, {started[0].pid: "sleep"})

    @unittest.skipUnless(os.path.isdir("/proc/self"), "/proc")
    def test_what_the_session_bus_starts_is_no_writer(self):
        # VisIt's GUI may start a session bus, which starts others in turn
        # (at-spi-bus-launcher). But a suite run from a terminal that a bus
        # started passes the same variables on to its ranks.
        note = os.path.join(self.root, "stage-a", "run_result.json.launcher")
        bus = "unix:path=/tmp/vv-test-bus"

        def child(address):
            env = dict(os.environ, VV_LAUNCHER_NOTE=note, DBUS_STARTER_ADDRESS=address)
            proc = subprocess.Popen(["sleep", "30"], env=env)
            self.addCleanup(proc.wait)
            self.addCleanup(proc.kill)
            for _ in range(100):  # until it has exec'd
                with open("/proc/{0}/comm".format(proc.pid)) as handle:
                    if handle.read().strip() == "sleep":
                        return proc.pid
                time.sleep(0.05)

        child(bus)
        self.assertEqual(test_suite._processes_of_run(note), {})
        with mock.patch.dict(os.environ, DBUS_STARTER_ADDRESS="unix:path=/tmp/mine"):
            rank = child("unix:path=/tmp/mine")
            self.assertEqual(test_suite._processes_of_run(note), {rank: "sleep"})

    def test_a_stop_just_after_the_answer_still_keeps_the_stage(self):
        class Answer(str):
            """Ranks are left; the stop lands before that is written down."""

            asked = 0

            def __bool__(self):
                Answer.asked += 1
                if Answer.asked == 1:
                    raise KeyboardInterrupt
                return True

        answer = Answer("a rank is still there")
        checkout = os.path.join(self.root, "checkout", "ex99_demo")
        keep = []
        with mock.patch.object(
            test_suite, "_ranks_may_still_write", return_value=answer
        ), self.assertRaises(KeyboardInterrupt) as stop:
            self.local(
                self.writes({"succeeded": True}), self.ns("mpirun"), keep, checkout
            )
        self.assertIn(
            "a rank is still there", getattr(stop.exception, test_suite.LEFT_RUNNING)
        )
        self.assertIn(test_suite.UNSETTLED, keep)

    def test_a_stopped_suite_is_done_before_slurm_kills_it(self):
        # KillWait is 30 s by default: from the job's SIGTERM to its SIGKILL.
        self.assertLess(
            test_suite.STOP_GRACE + test_suite.KILL_WAIT + test_suite.RANKS_STOP_WAIT,
            30,
        )

    def test_a_note_that_cannot_be_read_is_no_word(self):
        gone = os.path.join(self.root, "no", "note")
        self.assertTrue(test_suite._ranks_may_still_write(self.ns(), gone, 0))

    def told_runner(self, command, timeout, before="", signal_when=None):
        """The runner on its own, in a group of its own, with one SIGTERM to
        the group once `signal_when` exists: (its note, how long it took)."""
        note = os.path.join(self.root, "note")
        code = (
            "import os, sys; sys.path.insert(0, {0!r}); import run_tests\n"
            "run_tests.storage_probe.probe = lambda *a, **k: {{}}\n"
            "run_tests.storage_probe.describe = lambda p: ''\n{1}\n"
            "run_tests._execute({2!r}, {3!r}, dict(os.environ), {4!r})\n"
        ).format(HERE, before, command, self.testing, timeout)
        began = time.time()
        proc = subprocess.Popen(
            [sys.executable, "-c", code],
            env=dict(os.environ, VV_LAUNCHER_NOTE=note, VV_NO_NODE_TELEMETRY="1"),
            stdout=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        if signal_when:
            for _ in range(600):
                if os.path.exists(signal_when):
                    break
                time.sleep(0.05)
            test_suite._signal_group(proc.pid, 15)
        self.assertEqual(proc.wait(timeout=40), -15)
        with open(note) as handle:
            return handle.read(), time.time() - began

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_stop_before_the_launcher_exists_is_passed_on(self):
        # A launcher that ends well on the signal: only the count can say
        # that it was told to stop.
        said, took = self.told_runner(
            ["bash", "-c", "trap 'exit 0' TERM; while :; do sleep 0.1; done"],
            60,
            "real = run_tests.subprocess.Popen\n"
            "def late(*a, **k):\n"
            "    os.kill(os.getpid(), 15)\n"
            "    child = real(*a, **k)\n"
            "    run_tests.time.sleep(0.5)\n"  # its trap is set by then
            "    return child\n"
            "run_tests.subprocess.Popen = late",
        )
        self.assertLess(took, 15)
        self.assertEqual(said, "told to stop 2 times")

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_stop_during_the_timeouts_grace_is_the_second_one(self):
        down = os.path.join(self.root, "down")
        trap = "trap 'touch {0}; sleep 1; exit 0' TERM; while :; do sleep 0.1; done"
        said, _ = self.told_runner(
            ["bash", "-c", trap.format(down)], 1, signal_when=down
        )
        self.assertEqual(said, "told to stop 2 times")

    def test_the_runner_records_that_the_vignette_reached_its_end(self):
        import run_tests

        results = os.path.join(self.testing, "ex99_demo_results.json")
        write = "import json,sys; json.dump({'status': sys.argv[1]}, open(%r, 'w'))"
        for status, extra in (("ok", ""), ("failed", "; sys.exit(1)")):
            payload = self.execute(
                [sys.executable, "-c", write % results + extra, status], 60
            )
            self.assertEqual(payload["vignette_status"], status)
        os.utime(results, (1, 1))  # an earlier run's
        payload = self.execute([sys.executable, "-c", "pass"], 60)
        self.assertNotIn("vignette_status", payload)
        self.assertEqual(run_tests.launcher_state(0, 0), run_tests.LAUNCHER_OVER)

    # -- a result stands only when all of it came back ------------------------
    def test_a_lost_reader_during_the_copy_back_is_no_success(self):
        # stdout a pipe whose reader has gone and a full quota: the print of
        # the problem raised, so nobody heard of it.
        def local(test_dir, args, run_dir=None, keep=None):
            for i in range(3):
                self.write(os.path.join(run_dir, "output", "f%d.png" % i), "new")
            return {"succeeded": True, "vignette_status": "ok"}

        for broken in (BrokenPipeError(32, "Broken pipe"), SystemExit(143)):
            with self.subTest(broken=broken):
                with mock.patch.object(
                    test_suite, "run_local_test", local
                ), mock.patch.object(
                    test_suite, "copy_back", side_effect=broken
                ), mock.patch.object(
                    test_suite, "repo_state", lambda: None
                ), mock.patch(
                    "sys.stdout"
                ):
                    with self.assertRaises(type(broken)):
                        test_suite.run_test(
                            self.vignette,
                            "ex99_demo",
                            self.args("--no-metrics", "--stage-dir", self.stage),
                        )
                result = test_suite.read_run_result(self.testing)
                self.assertFalse(result["succeeded"])
                self.assertIn("did not all come back", result["staging_error"])
                self.assertTrue(test_suite.not_blessable(result))

    def test_a_problem_is_returned_although_printing_it_fails(self):
        run_dir, snapshot = test_suite.stage_copy(self.vignette, self.stage)
        self.write(os.path.join(run_dir, "output", "f.png"), "new")
        gone = mock.Mock()
        gone.write.side_effect = BrokenPipeError(32, "Broken pipe")
        with mock.patch.object(
            test_suite, "_copy_file_back", side_effect=OSError(122, "quota")
        ), mock.patch("sys.stdout", gone):
            problems = test_suite.copy_back(run_dir, self.vignette, snapshot)
        self.assertEqual(len(problems), 1)

    def test_a_launch_failure_leaves_nothing_to_keep(self):
        # The real runner, with no pvbatch to start.
        keep, env = [], {"PARAVIEW_PATH": "/none", "PATH": "/usr/bin:/bin"}
        args = self.args("--launcher", "mpirun", "--ranks", "2", "--no-metrics")
        with mock.patch.dict(os.environ, env), mock.patch.object(
            test_suite, "BASELINE_REF_ROOT", None
        ):
            result = test_suite.run_local_test(self.vignette, args, keep=keep)
        self.assertEqual(result["returncode"], 127)
        self.assertEqual(keep, [])

    def test_a_submitted_job_is_not_judged_by_an_older_local_run(self):
        test_suite.write_run_result_file(
            self.testing, {"succeeded": True, "vignette_status": "ok"}
        )
        with mock.patch.object(
            test_suite, "submit_cluster_test", return_value="7"
        ), mock.patch("sys.stdout"):
            test_suite.run_test(self.vignette, "ex99_demo", self.args("--submit"))
        result = test_suite.read_run_result(self.testing)
        self.assertFalse(result["succeeded"])
        self.assertNotIn("vignette_status", result)

    def execute(self, command, timeout):
        import run_tests

        with mock.patch.object(
            run_tests.storage_probe, "probe", return_value={}
        ), mock.patch.object(
            run_tests.storage_probe, "describe", return_value=""
        ), mock.patch.object(
            run_tests, "job_owns_its_nodes", return_value=False
        ), mock.patch(
            "sys.stdout"
        ):
            return run_tests._execute(
                command, self.testing, dict(os.environ), timeout, announce_verdict=False
            )

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_timeout_lets_the_launcher_stop_its_ranks(self):
        told = os.path.join(self.root, "told")
        ready = os.path.join(self.root, "ready")
        script = (
            "trap 'touch {0}; kill $c; exit 1' TERM; sleep 60 & c=$!; "
            "touch {1}; wait".format(told, ready)
        )
        payload = self.execute(["bash", "-c", script], 2)
        self.assertTrue(os.path.exists(ready))
        self.assertTrue(payload["timed_out"])
        self.assertTrue(os.path.exists(told))

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_command_that_ignores_sigterm_is_still_killed(self):
        import run_tests

        with mock.patch.object(run_tests, "TERMINATE_GRACE", 0.3):
            payload = self.execute(
                ["bash", "-c", "trap '' TERM; echo $$; while :; do :; done"], 1
            )
        self.assertTrue(payload["timed_out"])
        with open(os.path.join(self.testing, "output.log")) as handle:
            pid = int(handle.read())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    # -- every signal that stops the suite ----------------------------------
    def restore_signals(self):
        import signal

        for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            self.addCleanup(signal.signal, n, signal.getsignal(n))
        for name in ("stdout", "stderr"):
            self.addCleanup(setattr, sys, name, getattr(sys, name))
        return signal

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGHUP"), "POSIX signals")
    def test_a_closed_terminal_stops_the_run_and_copies_back(self):
        signal = self.restore_signals()
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        test_suite.install_stop_handlers()
        self.assertNotEqual(signal.getsignal(signal.SIGHUP), signal.SIG_DFL)
        with self.assertRaises(SystemExit) as stopped:
            with test_suite.staged_run(
                self.vignette, mock.Mock(stage_dir=self.stage), []
            ) as run_dir:
                self.write(os.path.join(run_dir, "output", "f0.png"), "0")
                os.kill(os.getpid(), signal.SIGHUP)
        self.assertEqual(stopped.exception.code, 128 + signal.SIGHUP)
        self.assertTrue(os.path.isfile(os.path.join(self.vignette, "output", "f0.png")))
        # Slurm and the job script each send one: the next is ignored.
        for n in (signal.SIGTERM, signal.SIGHUP):
            self.assertEqual(signal.getsignal(n), signal.SIG_IGN)

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGHUP"), "POSIX signals")
    def test_a_run_under_nohup_outlives_the_terminal(self):
        signal = self.restore_signals()
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        test_suite.install_stop_handlers()
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGHUP"), "POSIX signals")
    def test_a_closed_terminal_during_the_copy_back_waits_for_it(self):
        signal = self.restore_signals()
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        test_suite.install_stop_handlers()
        reached = []
        with self.assertRaises(SystemExit):
            with test_suite._stops_held():
                os.kill(os.getpid(), signal.SIGHUP)
                reached.append(1)
        self.assertEqual(reached, [1])

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGHUP"), "POSIX signals")
    def test_printing_after_the_terminal_closed_does_not_raise(self):
        self.restore_signals()
        code = (
            "import os, signal, sys; sys.path.insert(0, {0!r}); import test_suite\n"
            "signal.signal(signal.SIGHUP, signal.SIG_DFL)\n"
            "test_suite.install_stop_handlers()\n"
            "try:\n"
            "    os.kill(os.getpid(), signal.SIGHUP); signal.pause()\n"
            "except SystemExit:\n"
            "    print('x' * 100000, flush=True)\n"
            "    open({1!r}, 'w').close()\n"
        ).format(HERE, os.path.join(self.root, "cleaned"))
        proc = subprocess.Popen(
            [sys.executable, "-c", code],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            restore_signals=True,
        )
        proc.stdout.close()  # the reader went with the terminal
        proc.wait(timeout=60)
        self.assertTrue(os.path.exists(os.path.join(self.root, "cleaned")))

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGHUP"), "POSIX signals")
    def test_output_to_a_file_is_kept_after_the_terminal_closed(self):
        signal = self.restore_signals()
        with open(os.path.join(self.root, "suite.log"), "w") as log:
            reader, writer = os.pipe()
            os.close(reader)
            with os.fdopen(writer, "w") as pipe:
                sys.stdout, sys.stderr = log, pipe
                test_suite._drop_lost_output(signal.SIGTERM)
                self.assertIs(sys.stderr, pipe)
                test_suite._drop_lost_output(signal.SIGHUP)
                self.assertIs(sys.stdout, log)
                self.assertIsNot(sys.stderr, pipe)
                sys.stderr.close()

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGHUP"), "POSIX signals")
    def test_a_held_sighup_drops_the_lost_output_at_once(self):
        signal = self.restore_signals()
        signal.signal(signal.SIGHUP, lambda *a: None)
        with mock.patch.object(test_suite, "_drop_lost_output") as drop:
            with test_suite._stops_held():
                os.kill(os.getpid(), signal.SIGHUP)
                time.sleep(0.05)
                drop.assert_called_once_with(signal.SIGHUP)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_stop_while_the_run_starts_leaves_nothing_running(self):
        signal = self.restore_signals()
        test_suite.install_stop_handlers()
        real, started = subprocess.Popen, []

        def popen(*a, **k):
            started.append(real(*a, **k))
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.05)
            return started[0]

        with mock.patch.object(test_suite.subprocess, "Popen", popen):
            with self.assertRaises(SystemExit):
                self.local("sleep 60")
        alive = started[0].poll() is None
        if alive:
            started[0].kill()
        self.assertFalse(alive)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_second_ctrl_c_still_kills_what_ignores_sigterm(self):
        proc = subprocess.Popen(
            ["bash", "-c", "trap '' TERM; echo up; while :; do sleep 0.1; done"],
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        self.addCleanup(proc.stdout.close)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        proc.stdout.readline()
        with mock.patch.object(
            test_suite, "_group_gone", side_effect=KeyboardInterrupt
        ):
            with self.assertRaises(KeyboardInterrupt):
                test_suite.stop_process_group(proc)
        self.assertEqual(proc.wait(timeout=10), -9)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_second_sigterm_does_not_cut_the_shutdown(self):
        signal = self.restore_signals()
        test_suite.install_stop_handlers()
        with self.assertRaises(SystemExit):
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGTERM)  # ignored, or this ends the test
        time.sleep(0.05)

    # -- the runner's verdict and its exit code agree -----------------------
    def test_a_success_with_a_failing_exit_code_is_a_suite_failure(self):
        result = self.local(self.writes({"succeeded": True}, "exit 1"))
        self.assertFalse(result["succeeded"])
        self.assertIn("exited 1", test_suite.suite_failure(result))
        saved = test_suite.read_run_result(self.testing)
        self.assertFalse(saved["succeeded"])

    def test_leftovers_that_needed_sigkill_keep_the_stage(self):
        keep = []
        with mock.patch.object(
            test_suite, "_group_gone", lambda *a: False
        ), mock.patch.object(test_suite, "stop_process_group", lambda p: False):
            result = self.local(self.writes({"succeeded": True}), keep=keep)
        self.assertIn("SIGKILL", result["processes_left_running"])
        self.assertEqual(len(keep), 1)

    def test_visit_leaves_no_provisional_success(self):
        # VisIt exits 0 pass or fail on Ibex; killed before its verdict was
        # worked out, the exit code's "succeeded" stayed as the result.
        self.execute([sys.executable, "-c", "pass"], 60)
        self.assertIsNone(test_suite.read_run_result(self.testing))

    # -- what is recorded ---------------------------------------------------
    def test_what_goes_into_the_history(self):
        for staged in (True, False):
            for result, recorded in (
                ({"succeeded": True}, True),
                ({"succeeded": False, "suite_error": "no verdict"}, False),
            ):
                with self.subTest(staged=staged, result=result):
                    extra = ["--stage-dir", self.stage] if staged else []
                    with mock.patch.object(
                        test_suite, "run_local_test", lambda *a, **k: dict(result)
                    ), mock.patch.object(
                        test_suite, "repo_state", lambda: None
                    ), mock.patch.object(
                        test_suite, "log_performance"
                    ) as log, mock.patch(
                        "sys.stdout"
                    ):
                        test_suite.run_test(
                            self.vignette, "ex99_demo", self.args(*extra)
                        )
                    self.assertEqual(log.called, recorded)
                    if recorded:
                        record = log.call_args[0][1]
                        self.assertEqual(record.get("output_staged", False), staged)

    def test_paths_given_to_the_runner_are_absolute(self):
        # The runner starts in the stage, not where the user typed the path.
        cmd, _ = test_suite.build_run_command(
            self.vignette, self.args("--data-dir", "some/data")
        )
        self.assertTrue(os.path.isabs(cmd[cmd.index("--data-dir") + 1]))
        inside = test_suite._in_checkout({"stdout_log": "/s/run/a.log"}, "/s/run", "ex")
        self.assertTrue(os.path.isabs(inside["stdout_log"]))
        # What VisIt's failure says to read: the stage is gone by then.
        crash = {"error": "exit 1. See /s/run/Testing/error.log"}
        self.assertEqual(
            test_suite._in_checkout(crash, "/s/run", "/c/ex")["error"],
            "exit 1. See /c/ex/Testing/error.log",
        )

    def test_either_slurm_variable_says_how_many_nodes(self):
        args = argparse.Namespace(
            test_type="ParaView", machine="local", launcher="mpirun", ranks=4, nodes=1
        )
        for name in ("SLURM_JOB_NUM_NODES", "SLURM_NNODES"):
            env = {"SLURMD_NODENAME": "n1", name: "2"}
            self.assertTrue(test_suite.stage_may_leave_this_node(args, env), name)


class StageOnTmp(unittest.TestCase):
    def test_the_ppn_script_lets_mpi_io_open_files_on_tmp(self):
        # /tmp is XFS on the ppn nodes, and Cray MPICH's MPI-IO refuses it:
        # ParaView's raw reader (ex13) read zeros from the stage and went on.
        with open(os.path.join(HERE, "shaheen_ppn_pv_suite.sbat")) as fh:
            text = fh.read()
        block = text[text.index("STAGE=${VV_STAGE_DIR") : text.index("STAGE_REPO=")]
        # An empty value matches no driver: every open would fail.
        for value, expected in ((None, "ufs:"), ("", "ufs:"), ("nfs:", "nfs:")):
            given = {} if value is None else {"ROMIO_FSTYPE_FORCE": value}
            done = subprocess.run(
                ["bash", "-c", block + "printenv ROMIO_FSTYPE_FORCE"],
                env=dict(given, VV_STAGE_DIR="/nvme/x", PATH="/bin:/usr/bin"),
                capture_output=True,
                text=True,
            )
            self.assertEqual(done.stdout.strip(), expected)

    def test_the_job_scripts_stage_on_tmp_whatever_tmpdir_says(self):
        # A site may point TMPDIR at the shared file system, which is what
        # staging is there to avoid.
        for script in JobScriptCleanup.SCRIPTS:
            with open(os.path.join(HERE, script)) as fh:
                text = fh.read()
            start = text.index("STAGE=${VV_STAGE_DIR")
            block = text[start : text.index("STAGE_REPO=", start)]
            for extra, expected in (
                ({}, "/tmp/vv-stage-7."),
                ({"VV_STAGE_DIR": "/nvme/x"}, "/nvme/x"),
            ):
                env = {
                    "TMPDIR": "/shared",
                    "SLURM_JOB_ID": "7",
                    "PATH": "/bin:/usr/bin",
                }
                done = subprocess.run(
                    ["bash", "-c", block + 'echo "$STAGE"'],
                    env=dict(env, **extra),
                    capture_output=True,
                    text=True,
                )
                stage = done.stdout.strip()
                if not extra:
                    self.addCleanup(shutil.rmtree, stage, True)
                self.assertTrue(stage.startswith(expected), script)


@unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
class OnlyAChildsGroupIsSignalled(unittest.TestCase):
    """killpg(1) is kill(-1): every process of the user (28 Dec 2026). The
    signal itself is replaced here, so a regression cannot send it."""

    def test_no_other_group_is_ever_signalled(self):
        for pid in (1, 0, -1, None, os.getpgrp()):
            with mock.patch.object(test_suite.os, "killpg") as killpg:
                with self.assertRaises(ValueError):
                    test_suite.stop_process_group(mock.Mock(pid=pid), grace=0)
                with self.assertRaises(ValueError):
                    test_suite._group_gone(pid, 0, mock.Mock())
            killpg.assert_not_called()


@unittest.skipUnless(os.path.isdir("/proc/self"), "needs /proc")
class ZombiesHaveEnded(unittest.TestCase):
    """In a container whose first process collects nobody, what a run left
    behind stays a zombie: the run waited 15 s for it, and was then failed as
    killed (independent review of #267)."""

    def test_a_group_of_zombies_is_gone(self):
        leader = subprocess.Popen(["true"], start_new_session=True)
        self.addCleanup(leader.wait)
        deadline = time.time() + 30
        while _is_running(leader.pid) and time.time() < deadline:
            time.sleep(0.02)
        nobody_waits = mock.Mock(returncode=0)
        self.assertTrue(test_suite._group_gone(leader.pid, 0, nobody_waits))

    def test_a_group_with_a_process_at_work_is_not(self):
        group = subprocess.Popen(
            ["bash", "-c", "sleep 30 & exec sleep 30"], start_new_session=True
        )
        self.addCleanup(group.wait)
        self.addCleanup(test_suite._signal_group, group.pid, signal.SIGKILL)
        self.assertFalse(test_suite._group_gone(group.pid, 0, mock.Mock(returncode=0)))

    @unittest.skipUnless(platform.machine() in ("x86_64", "aarch64"), "exit's number")
    def test_a_process_whose_first_thread_has_gone_is_at_work(self):
        # /code-review of #267: Linux shows it as a zombie too.
        exit_thread = {"x86_64": 60, "aarch64": 93}[platform.machine()]
        code = (
            "import ctypes, threading, time\n"
            "threading.Thread(target=time.sleep, args=(30,)).start()\n"
            "ctypes.CDLL(None).syscall({0}, 0)\n".format(exit_thread)
        )
        group = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
        self.addCleanup(group.wait)
        self.addCleanup(test_suite._signal_group, group.pid, signal.SIGKILL)
        deadline = time.time() + 30
        while _is_running(group.pid) and time.time() < deadline:
            time.sleep(0.02)
        self.assertFalse(_is_running(group.pid))  # it does read as a zombie
        self.assertFalse(test_suite._only_zombies(group.pid))

    def test_a_child_started_during_the_look_is_seen(self):
        looks = iter([[True], [True, False]])
        with mock.patch.object(test_suite, "_group_members", lambda pgid: next(looks)):
            self.assertFalse(test_suite._only_zombies(12345))


def _is_running(pid):
    """Whether the process is there and is not a zombie, which nobody may have
    collected yet (needs /proc)."""
    try:
        with open("/proc/{0}/stat".format(pid)) as handle:
            return handle.read().rpartition(") ")[2][:1] not in ("Z", "X")
    except OSError:
        return False


def _kill_quietly(pid):
    import signal

    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


class FourthReview(StagingBase):
    """CodeRabbit's fourth review of #267 (28 Dec 2026), by class."""

    def setUp(self):
        super().setUp()
        self.testing = os.path.join(self.vignette, "Testing")
        self.addCleanup(test_suite.UNWRITTEN_RESULTS.clear)
        self.addCleanup(test_suite.SELECTED_THIS_RUN.clear)
        self.addCleanup(self.next_invocation)
        # main() sets it for good, and other test files read it.
        local_run = mock.patch.object(test_suite, "LOCAL_RUN", test_suite.LOCAL_RUN)
        local_run.start()
        self.addCleanup(local_run.stop)
        report = os.path.join(HERE, "ParaView_m_summary_report.json")
        self.addCleanup(lambda: os.path.exists(report) and os.remove(report))
        self.results = os.path.join(self.testing, "ex99_demo_results.json")
        self.ask_sacct = getattr(test_suite, "_how_it_ended", None)
        self.ended("COMPLETED")

    def ended(self, state):
        """What Slurm's accounting says of every job from now on."""
        says = mock.patch.object(
            test_suite, "_how_it_ended", lambda job: state, create=True
        )
        says.start()
        self.addCleanup(says.stop)

    # main() writes its summary report beside test_suite.py: under a machine
    # name that no real report has.
    SCRATCH = ["--machine_name", "m"]

    def next_invocation(self):
        """Forget what only the process of one invocation knows."""
        test_suite.JUDGED.clear()
        test_suite.REFUSED_HERE.clear()
        test_suite.NOT_SUBMITTED.clear()
        test_suite.BLESSED.clear()
        test_suite.SQUEUE_SILENT.clear()
        test_suite.FAILED_PASSES.clear()

    def args(self, *extra):
        return test_suite.build_parser().parse_args(
            [self.repo, "--test_type", "ParaView"] + list(extra)
        )

    # -- placement: judged by what the vignette will be told ----------------
    def test_a_staged_run_refuses_placement_in_vignette_args(self):
        for given in (
            ["--machine=shaheen"],
            ["--machine", "shaheen"],
            ["--mach=ibex"],
            ["--ranks=2"],
            ["--rank", "2"],
            ["--timesteps=3", "--nodes=2"],
            ["--output-dir=/scratch/x"],
            ["--testing-dir", "/scratch/x"],
        ):
            with self.subTest(given=given):
                argv = [self.repo, "--test_type", "VisIt", "--stage-dir", self.stage]
                argv += ["--vignette-arg=" + g for g in given]
                err = io.StringIO()
                with mock.patch("sys.stderr", err), mock.patch("sys.stdout"):
                    with self.assertRaises(SystemExit) as stop:
                        test_suite.main(argv)
                self.assertEqual(stop.exception.code, 2)
                self.assertIn("--vignette-arg must not set", err.getvalue())

    def test_other_vignette_args_are_let_through(self):
        for given in (
            [],
            ["--timesteps=3", "--verbose"],
            ["--data-dir", "/data/ranks"],
            ["--help"],
            ["--my-own", "--ranks-are-not-this", "4"],
        ):
            with self.subTest(given=given):
                self.assertEqual(test_suite.stage_args_overridden(given), [])

    # -- an old verdict never outlives the output it was about --------------
    @unittest.skipIf(
        not hasattr(os, "geteuid") or os.geteuid() == 0, "root writes anywhere"
    )
    def test_a_run_whose_old_verdict_cannot_go_does_not_start(self):
        old = {"succeeded": True, "vignette_status": "ok"}
        image = os.path.join(self.vignette, "output", "old.png")
        for staged in (True, False):
            with self.subTest(staged=staged):
                test_suite.UNWRITTEN_RESULTS.clear()
                test_suite.write_run_result_file(self.testing, old)
                self.write(image, "old")
                result = os.path.join(self.testing, "run_result.json")
                os.chmod(result, 0o444)
                os.chmod(self.testing, 0o555)
                try:
                    with mock.patch.object(test_suite, "run_local_test") as ran:
                        with mock.patch("sys.stdout"):
                            args = self.args("--no-metrics", "--skip-preflight")
                            args.stage_dir = self.stage if staged else None
                            test_suite.run_test(self.vignette, "ex99_demo", args)
                    ran.assert_not_called()
                    self.assertTrue(test_suite.check_failure(self.testing, False))
                finally:
                    os.chmod(self.testing, 0o755)
                    os.chmod(result, 0o644)
                with open(image) as handle:  # what the old verdict is about
                    self.assertEqual(handle.read(), "old")
                self.assertEqual(self.runs(), [])

    def test_an_old_verdict_that_can_only_be_emptied_is(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": True})
        with mock.patch.object(test_suite.os, "remove", side_effect=OSError("no")):
            self.assertIsNone(test_suite.cannot_forget_result(self.testing))
        self.assertIsNone(test_suite.read_run_result(self.testing))

    # -- a submitted job: neither "did not run" nor a verdict to bless ------
    def numbers_only(self):
        """Leave one baseline, which a job that ends well agrees with."""
        shutil.rmtree(os.path.join(self.testing, "Baseline"))
        os.mkdir(os.path.join(self.testing, "Baseline"))
        self.write(
            os.path.join(self.testing, "Baseline", os.path.basename(self.results)),
            json.dumps({"status": "ok", "metrics": {}}),
        )

    def in_queue(self, active):
        """active: True, False, or None where nobody can be asked."""
        says = {True: "Slurm job 41 is still in the queue", False: "", None: None}
        return mock.patch.object(test_suite, "_still_at_work", lambda job: says[active])

    def submit(self, job="41", active=False):
        with mock.patch.object(
            test_suite, "submit_cluster_test", return_value=job
        ) as sbatch, self.in_queue(active), mock.patch("sys.stdout"):
            test_suite.run_test(self.vignette, "ex99_demo", self.args("--submit"))
        return sbatch.called

    def collect(self, *extra, active=False):
        """Whether --generate-metrics calls the vignette failed."""
        args = self.args("--generate-metrics", "--no-metrics", *extra)
        with self.in_queue(active), mock.patch("sys.stdout"):
            test_suite.run_test(self.vignette, "ex99_demo", args)
            return test_suite.check_failure(self.testing, False)

    def test_a_job_that_ends_during_the_collection_is_not_passed(self):
        # CodeRabbit on #267: the old output was compared while the job was
        # waiting, and the success it wrote next was joined to that.
        self.numbers_only()
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        self.submit()
        real = test_suite.judge_saved_run

        def then_the_job_ends(testing_dir):
            judged = real(testing_dir)
            self.write(self.results, json.dumps({"status": "ok", "n": 2}))
            return judged

        with mock.patch.object(
            test_suite, "judge_saved_run", then_the_job_ends
        ), mock.patch.object(test_suite, "compare_images") as compared:
            self.assertTrue(self.collect())
        compared.assert_not_called()
        report = self.report(selected=True)
        self.assertTrue(report["any_tests_failed"])
        self.assertFalse(self.collect())  # the next collection sees it whole

    def test_a_job_still_in_the_queue_is_not_collected(self):
        self.numbers_only()
        self.submit()
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        self.assertTrue(self.collect(active=True))
        self.assertIn(
            "still in the queue",
            test_suite.suite_failure(test_suite.read_run_result(self.testing)),
        )
        for active in (False, None):
            self.assertFalse(self.collect(active=active))

    def test_good_results_do_not_vouch_for_a_job_that_failed(self):
        # CodeRabbit on #304: a job can write its results and then crash, or
        # run into its time limit. A local run fails then.
        self.numbers_only()
        visit = os.path.join(self.root, "VisIt_Vignettes", "ex99_demo", "Testing")
        os.makedirs(visit)
        for status in ("ok", "skipped"):
            for state, paraview, visits in (
                ("COMPLETED", False, False),
                ("FAILED", True, False),  # VisIt's exit code says nothing
                ("TIMEOUT", True, True),
                ("OUT_OF_MEMORY", True, True),
                (None, False, False),  # no accounting: the results decide
                ("", True, True),  # it did not answer: not judged yet
            ):
                with self.subTest(status=status, state=state):
                    self.submit()
                    self.write(
                        self.results, json.dumps({"status": status, "metrics": {}})
                    )
                    self.ended(state)
                    self.assertEqual(self.collect(), paraview)
                    judged = test_suite.read_run_result(self.testing)
                    self.assertEqual(bool(judged.get("job_pending")), state == "")
                    if state == "TIMEOUT":
                        self.assertIn("job 41 ended as TIMEOUT", judged["error"])
                        failure = self.report(selected=True)["failed_runs"][0]
                        self.assertIn("TIMEOUT", failure["ex99_demo"]["detail"])
                    shutil.copy(self.results, visit)
                    shutil.copy(os.path.join(self.testing, "run_result.json"), visit)
                    with self.in_queue(False), mock.patch("sys.stdout"):
                        judged = test_suite.judge_saved_run(visit)
                    self.assertEqual(not judged["succeeded"], visits)

    def test_what_sacct_says(self):
        done = test_suite.subprocess.CompletedProcess
        silent = done([], 1, "", "Unable to contact slurmdbd")
        off = done([], 1, "", "Slurm accounting storage is disabled")
        late = test_suite.subprocess.TimeoutExpired("sacct", 60)
        for answers, says in (
            ([done([], 0, "COMPLETED\n", "")], "COMPLETED"),
            ([done([], 0, "CANCELLED by 41\n", "")], "CANCELLED"),
            # Written a moment after the job has left the queue.
            ([done([], 0, "RUNNING\n", ""), done([], 0, "FAILED\n", "")], "FAILED"),
            ([done([], 0, "COMPLETING\n", "")] * 3, ""),
            ([silent, done([], 0, "FAILED\n", "")], "FAILED"),
            ([silent] * 3, ""),
            ([late], ""),  # no second wait of a minute
            # Shaheen, 29 Dec 2026: for 15 to 51 s after the end of a job.
            ([done([], 0, "", "")] * 3, ""),
            ([off], None),
            ([FileNotFoundError("sacct")], None),
        ):
            with self.subTest(says=says), mock.patch.object(
                test_suite.subprocess, "run", side_effect=answers
            ), mock.patch.object(test_suite.time, "sleep"):
                self.assertEqual(self.ask_sacct("41"), says)
        self.assertIsNone(self.ask_sacct(test_suite.JOB_NUMBER_UNKNOWN))

    def test_a_vignette_named_twice_is_judged_once(self):
        # CodeRabbit on #304: a job that ended in between got two verdicts,
        # and the exit status and the summary disagreed.
        self.numbers_only()
        self.submit()
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        argv = [self.repo, "--test_type", "ParaView"] + self.SCRATCH
        argv += ["--generate-metrics", "--no-metrics", "--skip-preflight"]
        real, judged = test_suite.judge_saved_run, []
        with mock.patch.object(
            test_suite, "judge_saved_run", lambda d: judged.append(d) or real(d)
        ), self.in_queue(True), mock.patch("sys.stdout"):
            self.assertEqual(test_suite.main(argv + ["--test_number", "0", "0"]), 13)
        self.assertEqual(len(judged), 1)

    def test_nothing_runs_over_a_job_still_at_work(self):
        # Its results would be read as the new job's, or its output judged by
        # the new run's verdict (CodeRabbit on #267).
        self.submit("41")
        for active in (True, None):
            with self.subTest(active=active):
                self.assertFalse(self.submit("42", active=active))
                with self.in_queue(active), mock.patch.object(
                    test_suite, "run_local_test"
                ) as ran, mock.patch("sys.stdout"):
                    test_suite.run_test(
                        self.vignette, "ex99_demo", self.args("--no-metrics")
                    )
                ran.assert_not_called()
                self.assertIn(
                    "not run: Slurm job 41",
                    test_suite.suite_failure(test_suite.read_run_result(self.testing)),
                )
                self.next_invocation()
                self.assertEqual(
                    test_suite._saved_result(self.testing)["submitted_job"], "41"
                )
        # With its results there and no squeue to ask, it has ended.
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        self.assertTrue(self.submit("42", active=None))

    def test_the_note_is_there_before_the_job(self):
        # CodeRabbit on #267: a stop, or a full disk, between Slurm's yes and
        # the note left a job that nothing could collect.
        test_suite.write_run_result_file(self.testing, {"succeeded": True, "n": 1})

        def stopped(test_dir, script):
            raise KeyboardInterrupt

        with mock.patch.object(test_suite, "submit_cluster_test", stopped), mock.patch(
            "sys.stdout"
        ), self.assertRaises(KeyboardInterrupt):
            test_suite.run_test(self.vignette, "ex99_demo", self.args("--submit"))
        result = test_suite.read_run_result(self.testing)
        self.assertTrue(result["job_pending"])
        self.assertIn("number not recorded", test_suite.suite_failure(result))
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        self.assertTrue(test_suite.read_run_result(self.testing)["succeeded"])

    def test_no_note_no_job(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": True, "n": 1})
        with mock.patch.object(
            test_suite.tempfile, "mkstemp", side_effect=OSError("quota")
        ):
            self.assertFalse(self.submit())
        self.assertEqual(
            test_suite.read_run_result(self.testing), {"succeeded": True, "n": 1}
        )

    def test_what_squeue_and_sbatch_say(self):
        done = test_suite.subprocess.CompletedProcess
        invalid = "slurm_load_jobs error: Invalid job id specified"
        silent = done([], 1, "", "Unable to contact slurm controller")
        late = test_suite.subprocess.TimeoutExpired("squeue", 60)
        for answers, says in (
            ([done([], 0, "RUNNING\n", "")], "still in the queue"),
            ([done([], 0, "", "")], ""),
            ([done([], 1, "", invalid)], ""),
            ([silent, late, silent], "squeue fails"),  # never "it has ended"
            ([silent, done([], 0, "", "")], ""),
            ([FileNotFoundError("squeue")], None),
        ):
            with mock.patch.object(
                test_suite.subprocess, "run", side_effect=answers
            ) as asked, mock.patch.object(test_suite.time, "sleep"), mock.patch.dict(
                os.environ, SQUEUE_STATES="RUNNING"
            ):
                heard = test_suite._still_at_work("41")
            if says:
                self.assertIn(says, heard)
            else:
                self.assertEqual(heard, says)
            self.assertNotIn("SQUEUE_STATES", asked.call_args.kwargs["env"])
            test_suite.SQUEUE_SILENT.clear()
        with mock.patch.object(
            test_suite.subprocess, "run", return_value=silent
        ) as asked, mock.patch.object(test_suite.time, "sleep"):
            for job in ("41", "42"):  # the second one does not wait again
                self.assertIn(job, test_suite._still_at_work(job))
            self.assertEqual(asked.call_count, test_suite.SQUEUE_TRIES)
        test_suite.SQUEUE_SILENT.clear()
        for number in (test_suite.JOB_NUMBER_UNKNOWN, test_suite.JOB_UNCLEAR):
            self.assertIsNone(test_suite._still_at_work(number))
        self.write(os.path.join(self.vignette, "s.sbat"), "")
        failed = "sbatch: error: Batch job submission failed: "
        for answer, job in (
            (done([], 0, "Submitted batch job 41\n", ""), "41"),
            (done([], 0, "", ""), test_suite.JOB_NUMBER_UNKNOWN),
            (done([], 0, "975 core hours left\nSubmitted batch job 41\n", ""), "41"),
            (
                done([], 0, "Submitted batch job 41 on cluster b\n", ""),
                test_suite.JOB_NUMBER_UNKNOWN,
            ),
            (done([], 1, "", failed + "Invalid qos specification"), None),
            (
                done(
                    [],
                    1,
                    "",
                    failed + "Requested node configuration is not " "available",
                ),
                None,
            ),
            (
                done([], 1, "", failed + "Socket timed out on send/recv operation"),
                test_suite.JOB_UNCLEAR,
            ),
            (
                done([], 1, "", failed + "Unable to contact slurm controller"),
                test_suite.JOB_UNCLEAR,
            ),
            (
                done(
                    [], 1, "", "unknown option in plugstack.conf\n" + failed + "Timeout"
                ),
                test_suite.JOB_UNCLEAR,
            ),
            (done([], 1, "", "sbatch: unrecognized option '--x'"), None),
            (done([], 1, "", "sbatch: error: Invalid --time specification"), None),
            (
                done([], 1, "", "sbatch: error: Batch script contains DOS line breaks"),
                None,
            ),
            (done([], 1, "", ""), test_suite.JOB_UNCLEAR),
            (FileNotFoundError("sbatch"), None),
            (
                subprocess.TimeoutExpired("sbatch", test_suite.SBATCH_TIMEOUT),
                test_suite.JOB_UNCLEAR,
            ),
        ):
            with mock.patch.object(
                test_suite.subprocess, "run", side_effect=[answer]
            ) as run, mock.patch("sys.stdout"):
                self.assertEqual(
                    test_suite.submit_cluster_test(self.vignette, "s.sbat"), job
                )
            self.assertTrue(run.call_args[1].get("timeout"))

    def test_the_script_is_found_from_a_relative_repository_path(self):
        # On Shaheen, 28 Dec 2026: with "../" as the repository, as the README
        # gives it, sbatch could not open any script.
        self.write(os.path.join(self.vignette, "s.sbat"), "")
        bin_dir = os.path.join(self.root, "bin")
        sbatch = os.path.join(bin_dir, "sbatch")
        self.write(
            sbatch,
            '#!/bin/bash\n[ -r "$1" ] || { echo "Unable to open file $1" >&2; exit 1; }\n'
            'echo "Submitted batch job 41"\n',
        )
        os.chmod(sbatch, 0o755)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(os.path.join(self.repo, "Testing"))
        path = bin_dir + os.pathsep + os.environ["PATH"]
        with mock.patch.dict(os.environ, PATH=path), mock.patch("sys.stdout"):
            for root in ("..", self.repo):
                vignette = os.path.join(root, "ParaView_Vignettes", "ex99_demo")
                self.assertEqual(
                    test_suite.submit_cluster_test(vignette, "s.sbat"), "41"
                )

    def test_a_submission_nobody_can_vouch_for_keeps_its_note(self):
        # Pre-review of #267: sbatch can time out after the controller has
        # queued the job. The old local result was put back, and vouched for
        # what that job wrote.
        test_suite.write_run_result_file(
            self.testing, {"succeeded": True, "vignette_status": "ok"}
        )
        self.submit(test_suite.JOB_UNCLEAR)
        self.assertEqual(test_suite.NOT_SUBMITTED, ["ex99_demo"])
        self.assertFalse(self.submit("42", active=None))
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        with mock.patch.object(test_suite, "bless_test") as blessed:
            self.collect("--bless", active=None)
        blessed.assert_not_called()

    def earlier_output(self):
        """An earlier run's image, results and log; the image has a baseline."""
        from PIL import Image

        image = os.path.join(self.vignette, "output", "a.png")
        for path in (image, os.path.join(self.testing, "Baseline", "a.png")):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            Image.new("RGB", (8, 8), "red").save(path)
        paths = [
            image,
            os.path.join(self.vignette, "output", "frames", "old.png"),
            os.path.join(self.testing, "output.log"),
            os.path.join(self.testing, "other_results.json"),
            self.results,
        ]
        os.makedirs(os.path.dirname(paths[1]))
        for path in paths[1:]:
            self.write(path, json.dumps({"status": "ok", "metrics": {}}))
        self.write(
            os.path.join(self.testing, "Baseline", os.path.basename(self.results)),
            json.dumps({"status": "ok", "metrics": {}}),
        )
        return paths

    def aside(self):
        return [
            name
            for directory in (self.vignette, self.testing)
            for name in os.listdir(directory)
            if name.endswith(test_suite.ASIDE)
        ]

    def test_an_earlier_runs_output_is_not_collected_as_the_jobs(self):
        # Pre-review of #267: an image the job no longer makes was compared
        # from the earlier run, and passed. Pre-review of #304: ParaView's
        # ex12 counts the files that are new in output/, so a job that wrote
        # the same names again counted none, and failed.
        old = self.earlier_output()
        image = old[0]
        with open(image, "rb") as handle:
            png = handle.read()
        found = []

        def sbatch(*args):
            # The job may start before sbatch has answered.
            found.append(os.listdir(os.path.dirname(image)))
            found.append([path for path in old if os.path.lexists(path)])
            return "41"

        with mock.patch.object(
            test_suite, "submit_cluster_test", sbatch
        ), self.in_queue(False), mock.patch("sys.stdout"):
            test_suite.run_test(self.vignette, "ex99_demo", self.args("--submit"))
        self.assertEqual(found, [[], []])
        self.assertEqual(self.aside(), [])
        self.assertTrue(self.collect())  # no results yet
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        self.assertTrue(self.collect())  # no image
        with open(image, "wb") as handle:
            handle.write(png)
        self.assertTrue(self.collect(active=True))
        self.assertFalse(self.collect())

    def test_a_refused_submission_puts_the_earlier_output_back(self):
        old = self.earlier_output()
        # Left by a submission that was stopped half way.
        self.write(old[2] + test_suite.ASIDE, "older")
        before = {}
        for path in old:
            with open(path, "rb") as handle:
                before[path] = (handle.read(), os.stat(path).st_mtime_ns)
        self.submit(job=None)
        for path in old:
            with self.subTest(path=path), open(path, "rb") as handle:
                self.assertEqual(
                    (handle.read(), os.stat(path).st_mtime_ns), before[path]
                )
        self.assertEqual(self.aside(), [])

    def test_the_earlier_output_is_kept_while_there_may_be_no_job(self):
        # Independent review of 28b96936: with the controller down, sbatch's
        # answer is unclear, and the old output of a whole suite was deleted.
        old = self.earlier_output()
        os.chmod(os.path.dirname(old[0]), 0o770)
        self.submit(test_suite.JOB_UNCLEAR)
        self.assertEqual(len(self.aside()), 4)  # output/, two results, one log
        output = os.path.dirname(old[0])
        self.assertEqual(os.stat(output).st_mode & 0o777, 0o770)
        # Neither in the way of a staged run, nor of --clean.
        names = os.listdir(self.vignette)
        self.assertIn(
            "output" + test_suite.ASIDE,
            test_suite._copy_ignore(self.vignette)(self.vignette, names),
        )
        with mock.patch("sys.stdout"):
            test_suite.clean_test_files(self.testing)
        self.assertEqual(self.aside(), ["output" + test_suite.ASIDE])

    def test_a_stop_while_the_earlier_output_is_moved_undoes_it(self):
        old = self.earlier_output()
        real = os.rename

        for at in ("output", "output.log"):
            for renamed in (False, True):  # or just after (CodeRabbit on #304)

                def stopped(source, target, at=at, renamed=renamed):
                    stop = os.path.basename(source) == at
                    if renamed or not stop:
                        real(source, target)
                    if stop:
                        raise KeyboardInterrupt

                with self.subTest(at=at, renamed=renamed):
                    with mock.patch.object(test_suite.os, "rename", stopped):
                        with self.assertRaises(KeyboardInterrupt):
                            self.submit()
                    self.assertEqual([p for p in old if not os.path.exists(p)], [])
                    self.assertEqual(self.aside(), [])

    def test_output_that_cannot_be_set_aside_stops_the_submission(self):
        old = self.earlier_output()
        result = {"succeeded": True, "vignette_status": "ok"}
        test_suite.write_run_result_file(self.testing, result)
        real = os.rename

        def held(source, target):
            if source.endswith("output.log"):
                raise PermissionError(13, "Permission denied", source)
            return real(source, target)

        with mock.patch.object(test_suite.os, "rename", held):
            self.assertFalse(self.submit())
        self.assertEqual(test_suite.NOT_SUBMITTED, ["ex99_demo"])
        self.assertEqual([path for path in old if not os.path.exists(path)], [])
        self.assertEqual(self.aside(), [])
        self.assertEqual(test_suite.read_run_result(self.testing), result)

    def test_an_output_that_is_a_link_stays_one(self):
        self.numbers_only()
        output = os.path.join(self.vignette, "output")
        target = os.path.join(self.root, "scratch", "ex99")
        os.makedirs(target)
        self.write(os.path.join(target, "old.csv"), "1")
        shutil.rmtree(output, ignore_errors=True)
        os.symlink(target, output)
        self.submit(job=None)
        self.assertEqual(os.listdir(output), ["old.csv"])
        self.submit()
        self.assertTrue(os.path.islink(output))
        self.assertEqual(os.listdir(output), [])
        self.assertEqual(os.listdir(os.path.dirname(target)), ["ex99"])

    def test_the_queue_is_asked_before_the_results_are_read(self):
        # A job that ends in between has written all it will.
        self.submit()
        asked = []
        real = test_suite._vignette_results

        def results(testing_dir):
            self.assertTrue(asked)
            return real(testing_dir)

        with mock.patch.object(
            test_suite, "_still_at_work", lambda job: asked.append(job) or ""
        ), mock.patch.object(test_suite, "_vignette_results", results):
            test_suite.judge_saved_run(self.testing)
        self.assertEqual(asked, ["41"])

    def test_output_that_cannot_be_cleared_stops_the_local_run(self):
        # Pre-review of #267: the run went on, and an image it did not make
        # was compared from the earlier run.
        real = os.remove

        def refuse(path, *args, **kwargs):
            if path.endswith("old.png"):
                raise PermissionError(path)
            return real(path, *args, **kwargs)

        with mock.patch.object(test_suite.os, "remove", refuse), mock.patch.object(
            test_suite, "run_local_test"
        ) as ran, mock.patch("sys.stdout"):
            test_suite.run_test(self.vignette, "ex99_demo", self.args("--no-metrics"))
            self.assertTrue(test_suite.check_failure(self.testing, False))
        ran.assert_not_called()
        why = test_suite.suite_failure(test_suite.read_run_result(self.testing))
        self.assertIn("suite error: an earlier run's", why)  # nothing was staged
        self.assertIn("cannot be removed", why)

    def test_a_deleted_file_that_nfs_keeps_does_not_stop_the_run(self):
        # /code-review of #267: a viewer that still had an image open.
        output = os.path.join(self.vignette, "output")
        kept = [os.path.join(output, *p) for p in ((".nfs01",), ("frames", ".nfs02"))]
        real_file = os.path.join(output, "frames", "a.png")
        for path in kept + [real_file, os.path.join(output, "frames", "0.png")]:
            self.write(path, "x")
        stuck = {".nfs01", ".nfs02"}
        real = os.unlink

        def busy(path, *args, **kwargs):
            if os.path.basename(path) in stuck:
                raise OSError(16, "Device or resource busy", path)
            return real(path, *args, **kwargs)

        with mock.patch.object(test_suite.os, "remove", busy), mock.patch.object(
            test_suite.os, "unlink", busy
        ), mock.patch("sys.stdout"):
            self.assertIsNone(test_suite.clear_output_directory(self.vignette))
            self.assertFalse(os.path.exists(real_file))
            self.assertTrue(os.path.exists(kept[1]))
            self.write(real_file, "x")
            stuck.add("a.png")
            left = test_suite.clear_output_directory(self.vignette)
        self.assertIn("frames cannot be removed", left)

    def test_a_refused_bless_is_not_reported_as_recorded(self):
        # On Shaheen, 28 Dec 2026: "not blessed", then "Baselines recorded".
        self.numbers_only()
        self.submit()
        argv = [self.repo, "--test_type", "ParaView"] + self.SCRATCH
        argv += ["--no-metrics", "--bless", "--test_number", "1"]
        for active, extra in (
            (True, []),
            (True, ["--generate-metrics"]),
            (False, ["--generate-metrics"]),
        ):
            if not active:
                self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
            self.next_invocation()
            out = io.StringIO()
            with self.in_queue(active), mock.patch("sys.stdout", out):
                test_suite.main(argv + extra + ["--skip-preflight"])
            self.assertIn("Not blessed (see above)", out.getvalue())
            self.assertNotIn("Baselines recorded", out.getvalue())

    def test_only_what_was_recorded_is_reported_as_blessed(self):
        # Pre-review of #267: "Baselines recorded" after bless_test had refused
        # another host's shared set, and after a failed staging.
        argv = [self.repo, "--test_type", "ParaView"] + self.SCRATCH
        argv += ["--no-metrics", "--bless", "--test_number", "1", "--skip-preflight"]
        ran = {
            "succeeded": True,
            "returncode": 0,
            "timed_out": False,
            "vignette_status": "ok",
        }

        def bless(host, *extra):
            self.next_invocation()
            out = io.StringIO()
            with mock.patch.object(
                test_suite, "shared_baseline_host", lambda d: host
            ), mock.patch.object(
                test_suite, "run_local_test", lambda *a, **k: self.make_image() or ran
            ), mock.patch(
                "sys.stdout", out
            ):
                test_suite.main(argv + list(extra))
            return out.getvalue()

        stage = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, stage, True)
        with mock.patch.object(test_suite, "stage_copy", side_effect=OSError("full")):
            not_staged = bless(None, "--stage-dir", stage)
        for said in (bless("another-host"), not_staged):
            self.assertIn("Not blessed (see above)", said)
            self.assertNotIn("Baselines recorded", said)
        said = bless(None)
        self.assertIn("Baselines recorded", said)
        self.assertNotIn("Not blessed", said)

    def make_image(self):
        self.write(os.path.join(self.vignette, "output", "a.png"), "x")

    def test_an_output_that_cannot_be_listed_fails_that_vignette_only(self):
        # Pre-review of #267: the error ended the whole suite.
        self.make_image()
        with mock.patch.object(
            test_suite.os, "listdir", side_effect=PermissionError("no")
        ):
            left = test_suite.clear_output_directory(self.vignette)
        self.assertIn("cannot be read", left)

    def test_a_file_windows_holds_open_gets_a_moment(self):
        self.make_image()
        real, tries = os.remove, []

        def held(path, *args, **kwargs):
            tries.append(path)
            if len(tries) == 1:
                raise PermissionError(13, "in use", path)
            return real(path, *args, **kwargs)

        with mock.patch.object(test_suite.os, "remove", held), mock.patch.object(
            test_suite.os, "name", "nt"
        ), mock.patch.object(test_suite.time, "sleep"), mock.patch("sys.stdout"):
            self.assertIsNone(test_suite.clear_output_directory(self.vignette))
        self.assertEqual(tries.count(tries[0]), 2)

    def test_a_job_that_ends_between_two_passes_keeps_its_note(self):
        # Pre-review of #267: the second pass ran and its result was replaced
        # by the note, so the summary called a failed run passed.
        self.submit()
        argv = [self.repo, "--test_type", "ParaView"] + self.SCRATCH
        argv += ["--no-metrics"]
        argv += ["--skip-preflight", "--repeat", "2", "--test_number", "1"]
        says = iter(["Slurm job 41 is still in the queue", ""])
        with mock.patch.object(
            test_suite, "_still_at_work", lambda job: next(says)
        ), mock.patch.object(test_suite, "run_local_test") as ran, mock.patch(
            "sys.stdout"
        ):
            self.assertEqual(test_suite.main(argv), 13)
        ran.assert_not_called()
        report = self.report(selected=True)
        self.assertTrue(report["any_tests_failed"])
        self.assertEqual(test_suite._saved_result(self.testing)["submitted_job"], "41")

    def test_an_earlier_failed_pass_does_not_replace_a_jobs_note(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": False, "n": 1})
        failed = test_suite.snapshot_gate_files(self.testing)
        self.submit()
        test_suite.restore_gate_files(self.testing, failed)
        self.assertEqual(test_suite._saved_result(self.testing)["submitted_job"], "41")
        self.assertEqual(
            test_suite.read_run_result(self.testing), {"succeeded": False, "n": 1}
        )

    def unreadable_note(self):
        real = open

        def refuse(path, *args, **kwargs):
            if str(path).endswith("run_result.json") and "w" not in str(args):
                raise PermissionError(13, "Permission denied", path)
            return real(path, *args, **kwargs)

        return mock.patch("builtins.open", refuse)

    def test_repeat_leaves_a_note_that_cannot_be_read(self):
        # Recheck of #304: the end of --repeat put back "no result", and so
        # removed the note that every pass had refused to touch.
        self.submit()
        argv = [self.repo, "--test_type", "ParaView", "--no-metrics"] + self.SCRATCH
        argv += ["--skip-preflight", "--repeat", "2", "--test_number", "1"]
        with self.unreadable_note(), mock.patch.object(
            test_suite, "run_local_test"
        ) as ran, mock.patch("sys.stdout"):
            self.assertEqual(test_suite.main(argv), 13)
        ran.assert_not_called()
        self.next_invocation()
        self.assertEqual(test_suite._saved_result(self.testing)["submitted_job"], "41")

    def test_a_note_that_could_not_be_read_at_first_still_counts(self):
        self.submit()
        with mock.patch.object(
            test_suite, "_read_run_result_file", return_value=None
        ), self.in_queue(True):
            self.assertIn("job 41", test_suite.job_in_the_way(self.testing))

    def test_a_note_that_cannot_be_read_may_be_a_jobs(self):
        # CodeRabbit on #304: it counted as no note, and --clean removed it.
        self.submit()
        with self.unreadable_note(), mock.patch("sys.stdout"):
            self.assertFalse(self.submit(job="42"))
            self.next_invocation()
            with mock.patch.object(test_suite, "clean_test_files"):
                left = test_suite.clean_tests(self.repo, [self.vignette], self.args())
            with mock.patch.object(test_suite, "run_local_test") as ran:
                test_suite.run_test(self.vignette, "ex99_demo", self.args())
        self.assertEqual(left, [self.vignette])
        self.assertFalse(ran.called)
        self.assertEqual(test_suite._saved_result(self.testing)["submitted_job"], "41")
        # Half-written JSON is a local run's: a job's note is written whole.
        with open(os.path.join(self.testing, "run_result.json"), "w") as fh:
            fh.write('{"succ')
        self.assertIsNone(test_suite.job_in_the_way(self.testing))

    def test_clean_leaves_a_job_at_work_its_note(self):
        argv = [self.repo, "--test_type", "ParaView", "--clean"]
        self.submit()
        note = os.path.join(self.testing, "run_result.json")
        with mock.patch.object(test_suite, "clean_test_files") as cleaned:
            with self.in_queue(True), mock.patch("sys.stdout"):
                self.assertEqual(test_suite.main(argv), 13)
            self.assertNotIn(mock.call(self.testing), cleaned.call_args_list)
            with self.in_queue(False), mock.patch("sys.stdout"):
                self.assertEqual(test_suite.main(argv), 0)
            self.assertIn(mock.call(self.testing), cleaned.call_args_list)
        self.assertTrue(os.path.exists(note))

    def test_nothing_is_submitted_when_testing_cannot_be_listed(self):
        # CodeRabbit on #304: the failed listing was noted as "no results
        # there", so an old one passed as the job's once it could be read.
        old = {"succeeded": True, "vignette_status": "ok"}
        test_suite.write_run_result_file(self.testing, old)
        self.write(self.results, json.dumps({"status": "skipped"}))
        real = os.listdir

        def refused(path="."):
            if os.path.realpath(path) == os.path.realpath(self.testing):
                raise PermissionError(13, "Permission denied", path)
            return real(path)

        with mock.patch.object(test_suite.os, "listdir", refused):
            self.assertFalse(self.submit())
        self.assertEqual(test_suite.NOT_SUBMITTED, ["ex99_demo"])
        self.assertEqual(test_suite.read_run_result(self.testing), old)
        # Unreadable at the collection instead: the job is not judged.
        self.submit()
        self.write(self.results, json.dumps({"status": "ok", "n": 2}))
        with mock.patch.object(test_suite.os, "listdir", refused):
            self.assertTrue(test_suite.read_run_result(self.testing)["job_pending"])
        self.assertEqual(
            test_suite.read_run_result(self.testing)["vignette_status"], "ok"
        )

    def test_a_vignette_named_twice_is_submitted_once(self):
        argv = [self.repo, "--test_type", "ParaView"] + self.SCRATCH
        argv += ["--submit", "--no-metrics"]
        argv += ["--skip-preflight", "--test_number", "0", "0"]
        with mock.patch.object(
            test_suite, "submit_cluster_test", return_value="41"
        ) as sbatch, self.in_queue(True), mock.patch("sys.stdout"):
            self.assertEqual(test_suite.main(argv), 0)
        self.assertEqual(sbatch.call_count, 1)

    def test_a_submission_that_was_refused_does_not_exit_0(self):
        argv = [self.repo, "--test_type", "ParaView"] + self.SCRATCH
        argv += ["--submit", "--no-metrics"]
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            missing = ["--skip-preflight", "--test_number", "99"]
            self.assertEqual(test_suite.main(argv + missing), 13)
            # It would bless nothing; or take a job's place while that one
            # still waits (CodeRabbit on #304).
            for flag in ("--bless", "--generate-metrics"):
                with self.subTest(flag=flag), self.assertRaises(SystemExit):
                    test_suite.main(argv + [flag])
        for job, code in (("41", 0), (None, 13)):
            test_suite.NOT_SUBMITTED.clear()
            with mock.patch.object(
                test_suite, "submit_cluster_test", return_value=job
            ), self.in_queue(False), mock.patch("sys.stdout"):
                self.assertEqual(test_suite.main(argv + ["--skip-preflight"]), code)
        test_suite.NOT_SUBMITTED.clear()

    def test_a_submitted_job_is_collected_once_it_has_finished(self):
        self.numbers_only()
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        test_suite.write_run_result_file(
            self.testing, {"succeeded": True, "vignette_status": "ok"}
        )
        self.submit()
        # The results there are the earlier run's.
        self.assertTrue(self.collect())
        self.assertIn(
            "job 41", test_suite.suite_failure(test_suite.read_run_result(self.testing))
        )
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}, "n": 2}))
        self.assertFalse(self.collect())
        result = test_suite.read_run_result(self.testing)
        self.assertTrue(result["succeeded"])
        self.assertIsNone(test_suite.suite_failure(result))
        with mock.patch.object(test_suite, "bless_test") as bless:
            self.collect("--bless")
        bless.assert_not_called()
        self.write(self.results, json.dumps({"status": "failed", "message": "bad"}))
        self.assertTrue(self.collect())
        self.assertEqual(test_suite.read_run_result(self.testing)["error"], "bad")

    def test_a_submission_that_failed_leaves_the_last_result(self):
        test_suite.write_run_result_file(self.testing, {"succeeded": True, "n": 1})
        self.submit(job=None)
        self.assertEqual(
            test_suite.read_run_result(self.testing), {"succeeded": True, "n": 1}
        )

    def test_a_finished_job_nobody_collected_is_no_pass(self):
        # Pre-review of #267: the summary paired the job's own "ok" with the
        # comparisons of an earlier run, and called the vignette passed.
        compared = os.path.join(self.testing, "results_comparison.json")
        self.write(compared, json.dumps({"status": "PASS"}))
        self.submit()
        self.assertFalse(os.path.exists(compared))
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        self.write(compared, json.dumps({"status": "PASS"}))
        for selected in (False, True):
            with self.subTest(selected=selected):
                report = self.report(selected)
                self.assertEqual(bool(report["skipped_tests"]), not selected)
                run = report["test_results"]["ex99_demo"]
                self.assertEqual(run["run_succeeded"], selected)

    def report(self, selected):
        """The summary report; `selected`: this invocation chose the vignette."""
        test_suite.SELECTED_THIS_RUN.clear()
        if selected:
            test_suite.SELECTED_THIS_RUN.add(os.path.realpath(self.testing))
        report, real = {}, json.dump

        def dump(obj, *a, **k):
            if isinstance(obj, dict) and "any_tests_failed" in obj:
                report.update(obj)
            return real(obj, *a, **k)

        with mock.patch.object(test_suite.json, "dump", dump), mock.patch("sys.stdout"):
            test_suite.create_summary_report(
                os.path.dirname(self.vignette),
                "ParaView",
                "m",
                False,
                check_performance=False,
            )
        return report

    def test_a_refused_resubmission_does_not_fail_the_waiting_job(self):
        self.submit()
        self.submit(job=None)
        self.assertTrue(test_suite.read_run_result(self.testing)["job_pending"])
        self.write(self.results, json.dumps({"status": "ok", "metrics": {}}))
        result = test_suite.read_run_result(self.testing)
        self.assertTrue(result["succeeded"])
        self.assertIsNone(test_suite.suite_failure(result))
        self.assertNotIn("job_pending", result)

    def test_the_report_calls_a_waiting_job_not_run_unless_collected(self):
        self.submit()
        for selected in (False, True):
            with self.subTest(selected=selected):
                report = self.report(selected)
                self.assertEqual(report["any_tests_failed"], selected)
                self.assertEqual(bool(report["skipped_tests"]), not selected)


if __name__ == "__main__":
    unittest.main()
