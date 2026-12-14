#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_output_staging.py -- vignette output goes to node-local storage while
# the vignette is timed (--stage-dir)
#
# Shaheen's /scratch was slow to write on 7 and 8 Dec 2026 (600-1150 ms per
# write before vignettes), so most records were held. James chose (9 Dec) to
# write a vignette's output and the runner's logs to node-local /tmp during
# the timed run and move them to the vignette directory afterwards, so
# writing them is not timed. Several vignettes (ex02-ex06) write
# through a fixed "<script dir>/output" path and are frozen, so output/
# itself becomes a symlink into the stage, not a --output-dir argument.
#
# Author: James Kress, <james@jameskress.com>

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_suite  # noqa: E402


class StagingBase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.vignette = os.path.join(self.root, "ParaView_Vignettes", "ex99_demo")
        os.makedirs(os.path.join(self.vignette, "Testing", "Baseline"))
        os.makedirs(os.path.join(self.vignette, "output"))
        self.stage = os.path.join(self.root, "node-tmp")

    def output(self, *parts):
        return os.path.join(self.vignette, "output", *parts)


class Staging(StagingBase):
    def test_writes_during_the_run_land_in_the_stage(self):
        staged = test_suite.stage_begin(self.vignette, self.stage)
        self.assertTrue(os.path.islink(self.output()))
        # A frozen vignette writing through its fixed <script dir>/output path.
        with open(self.output("frame_0001.png"), "w") as fh:
            fh.write("png")
        with open(os.path.join(self.vignette, "Testing", "output.log"), "w") as fh:
            fh.write("log")
        self.assertTrue(
            os.path.isfile(os.path.join(staged, "output", "frame_0001.png"))
        )
        self.assertTrue(os.path.isfile(os.path.join(staged, "output.log")))

    def test_afterwards_everything_is_back_as_real_files(self):
        test_suite.stage_begin(self.vignette, self.stage)
        os.makedirs(self.output("frames"))
        with open(self.output("frames", "a.png"), "w") as fh:
            fh.write("png")
        with open(os.path.join(self.vignette, "Testing", "error.log"), "w") as fh:
            fh.write("err")
        test_suite.stage_end(self.vignette, self.stage)
        self.assertFalse(os.path.islink(self.output()))
        self.assertTrue(os.path.isdir(self.output()))
        self.assertEqual(open(self.output("frames", "a.png")).read(), "png")
        log = os.path.join(self.vignette, "Testing", "error.log")
        self.assertFalse(os.path.islink(log))
        self.assertEqual(open(log).read(), "err")
        # This vignette's part is removed; the stage directory belongs to
        # whoever gave --stage-dir (the job script removes its own).
        self.assertFalse(os.path.exists(os.path.join(self.stage, "ParaView_Vignettes")))

    def test_a_log_the_runner_replaced_is_kept(self):
        test_suite.stage_begin(self.vignette, self.stage)
        log = os.path.join(self.vignette, "Testing", "output.log")
        os.remove(log)
        with open(log, "w") as fh:
            fh.write("written directly")
        test_suite.stage_end(self.vignette, self.stage)
        self.assertEqual(open(log).read(), "written directly")

    def test_staged_output_restores_even_when_the_run_raises(self):
        args = mock.Mock(stage_dir=self.stage)

        def boom(test_dir, run_args):
            with open(self.output("partial.png"), "w") as fh:
                fh.write("x")
            raise RuntimeError("runner crashed")

        with self.assertRaises(RuntimeError):
            with test_suite.staged_output(self.vignette, args, []):
                boom(self.vignette, args)
        self.assertFalse(os.path.islink(self.output()))
        self.assertTrue(os.path.isfile(self.output("partial.png")))

    def test_without_a_stage_dir_nothing_changes(self):
        args = mock.Mock(stage_dir=None)
        seen = {}

        def run(test_dir, run_args):
            seen["link"] = os.path.islink(self.output())
            return {"succeeded": True}

        with test_suite.staged_output(self.vignette, args, []):
            run(self.vignette, args)
        self.assertFalse(seen["link"])

    def test_the_option_exists(self):
        args = test_suite.build_parser().parse_args(
            ["../", "--test_type", "ParaView", "--stage-dir", "/tmp/x"]
        )
        self.assertEqual(args.stage_dir, "/tmp/x")


# Pre-review of #267 (14 Dec 2026): staging must never lose output, never
# break the next run, and never stop the suite.
class CopyBackFailure(StagingBase):
    def write_frames(self, n):
        for i in range(n):
            with open(self.output("f{0}.png".format(i)), "w") as fh:
                fh.write(str(i))

    def failing_second_move(self):
        real = shutil.move
        calls = []

        def move(src, dst):
            calls.append(src)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real(src, dst)

        return mock.patch.object(test_suite.shutil, "move", side_effect=move)

    def test_a_failed_move_back_loses_nothing_and_does_not_raise(self):
        staged = test_suite.stage_begin(self.vignette, self.stage)
        self.write_frames(3)
        with self.failing_second_move():
            problems = test_suite.stage_end(self.vignette, self.stage)
        self.assertTrue(problems)
        self.assertIn("No space left", problems[0])
        # The link and the stage stay; every frame is reachable somewhere.
        self.assertTrue(os.path.islink(self.output()))
        holding = self.output() + test_suite.UNSTAGE_SUFFIX
        found = set(os.listdir(holding)) | set(
            os.listdir(os.path.join(staged, "output"))
        )
        self.assertEqual(found, {"f0.png", "f1.png", "f2.png"})

    def test_the_runs_own_error_is_not_replaced(self):
        args = mock.Mock(stage_dir=self.stage)
        problems = []
        with self.failing_second_move():
            with self.assertRaises(RuntimeError):
                with test_suite.staged_output(self.vignette, args, problems):
                    self.write_frames(3)
                    raise RuntimeError("vignette crashed")
        self.assertTrue(problems)

    def test_sigterm_moves_output_back(self):
        import signal

        old = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, old)
        test_suite.install_sigterm_handler()
        args = mock.Mock(stage_dir=self.stage)
        with self.assertRaises(SystemExit) as caught:
            with test_suite.staged_output(self.vignette, args, []):
                self.write_frames(2)
                os.kill(os.getpid(), signal.SIGTERM)
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)
        self.assertFalse(os.path.islink(self.output()))
        self.assertEqual(sorted(os.listdir(self.output())), ["f0.png", "f1.png"])


class Leftovers(StagingBase):
    def test_a_dangling_link_from_a_killed_run_is_removed(self):
        shutil.rmtree(self.output())
        os.symlink(
            "/nonexistent/vv-stage-1/ParaView_Vignettes/ex99_demo/output", self.output()
        )
        log = os.path.join(self.vignette, "Testing", "output.log")
        os.symlink(
            "/nonexistent/vv-stage-1/ParaView_Vignettes/ex99_demo/output.log", log
        )
        self.assertIsNone(test_suite.reclaim_staging_links(self.vignette))
        self.assertFalse(os.path.lexists(self.output()))
        self.assertFalse(os.path.lexists(log))

    def test_a_live_link_is_refused_not_cleared(self):
        other = os.path.join(
            self.root, "other-job", "ParaView_Vignettes", "ex99_demo", "output"
        )
        os.makedirs(other)
        open(os.path.join(other, "theirs.png"), "w").close()
        shutil.rmtree(self.output())
        os.symlink(other, self.output())
        why = test_suite.reclaim_staging_links(self.vignette)
        self.assertIn("still exists", why)
        self.assertTrue(os.path.isfile(os.path.join(other, "theirs.png")))

    def test_a_hand_made_link_is_left_alone(self):
        disk = os.path.join(self.root, "big-disk", "ex99-out")
        os.makedirs(disk)
        open(os.path.join(disk, "old.png"), "w").close()
        shutil.rmtree(self.output())
        os.symlink(disk, self.output())
        self.assertIsNone(test_suite.reclaim_staging_links(self.vignette))
        self.assertTrue(os.path.islink(self.output()))
        with mock.patch("sys.stdout"):
            test_suite.clear_output_directory(self.vignette)
        self.assertEqual(os.listdir(disk), [])  # cleared through, as before

    def test_a_holding_directory_from_an_interrupted_move_is_removed(self):
        os.makedirs(self.output() + test_suite.UNSTAGE_SUFFIX)
        self.assertIsNone(test_suite.reclaim_staging_links(self.vignette))
        self.assertFalse(os.path.exists(self.output() + test_suite.UNSTAGE_SUFFIX))


class StageDirChecks(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)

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
        with self.assertRaises(SystemExit):
            with mock.patch("sys.stderr"):
                test_suite.main(
                    [self.repo, "--test_type", "ParaView", "--stage-dir", self.repo]
                )


class RunTestStaging(StagingBase):
    """run_test with staging: the clock and the failure paths."""

    def run_test(self, run_result, problems=()):
        clock = {"t": 1000.0}
        captured = {}

        def tick(seconds):
            clock["t"] += seconds

        real_begin, real_end = test_suite.stage_begin, test_suite.stage_end

        def begin(test_dir, root):
            tick(500)  # slow shared file system: must not be timed
            return real_begin(test_dir, root)

        def end(test_dir, root):
            tick(500)
            return list(problems) or real_end(test_dir, root)

        def local(test_dir, args):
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
        ), mock.patch.object(test_suite, "stage_begin", begin), mock.patch.object(
            test_suite, "stage_end", end
        ), mock.patch.object(
            test_suite, "run_local_test", local
        ), mock.patch.object(
            test_suite, "gather_metrics", gather
        ), mock.patch.object(
            test_suite, "repo_state", lambda: None
        ), mock.patch(
            "sys.stdout"
        ):
            with self.assertRaises(Stop):
                test_suite.run_test(self.vignette, "ex99_demo", args)
        return captured

    def test_the_clock_leaves_out_staging(self):
        captured = self.run_test({"succeeded": True})
        self.assertEqual(captured["elapsed"], 7)

    def test_a_failed_move_back_fails_only_this_vignette(self):
        captured = self.run_test({"succeeded": True}, problems=["disk full"])
        self.assertFalse(captured["run_result"]["succeeded"])
        self.assertEqual(captured["run_result"]["staging_error"], "disk full")
        written = test_suite.read_run_result(os.path.join(self.vignette, "Testing"))
        self.assertFalse(written["succeeded"])

    def test_a_live_foreign_link_stops_the_vignette_not_the_suite(self):
        other = os.path.join(
            self.root, "other-job", "ParaView_Vignettes", "ex99_demo", "output"
        )
        os.makedirs(other)
        shutil.rmtree(self.output())
        os.symlink(other, self.output())
        args = mock.Mock(submit=False, generate_metrics=False, stage_dir=self.stage)
        with mock.patch.object(test_suite, "run_local_test") as local, mock.patch(
            "sys.stdout"
        ):
            test_suite.run_test(self.vignette, "ex99_demo", args)
        local.assert_not_called()
        written = test_suite.read_run_result(os.path.join(self.vignette, "Testing"))
        self.assertFalse(written["succeeded"])
        self.assertIn("still exists", written["error"])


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
    """The Shaheen suites remove their stage on exit only when nothing in the
    clone links into it (a killed run's files are behind those links)."""

    SCRIPTS = (
        "shaheen_pv_suite.sbat",
        "shaheen_visit_suite.sbat",
        "shaheen_ppn_pv_suite.sbat",
        "shaheen_ppn_visit_suite.sbat",
    )

    def cleanup_function(self, script):
        with open(os.path.join(HERE, script)) as fh:
            text = fh.read()
        start = text.index("stage_cleanup() {")
        return text[start : text.index("\n}\n", start) + 3]

    def run_cleanup(self, script, link):
        import subprocess

        root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        stage = os.path.join(root, "stage")
        repo = os.path.join(root, "repo", "ParaView_Vignettes", "ex01", "Testing")
        os.makedirs(os.path.join(stage, "ParaView_Vignettes", "ex01", "output"))
        os.makedirs(repo)
        if link:
            os.symlink(
                os.path.join(stage, "ParaView_Vignettes", "ex01", "output.log"),
                os.path.join(repo, "output.log"),
            )
        body = self.cleanup_function(script) + "stage_cleanup\n"
        env = dict(os.environ, STAGE_OWNED=stage, STAGE_REPO=os.path.join(root, "repo"))
        subprocess.run(["bash", "-c", body], env=env, check=True, capture_output=True)
        return os.path.exists(stage)

    def test_a_linked_stage_is_kept_and_a_free_one_removed(self):
        for script in self.SCRIPTS:
            with self.subTest(script=script):
                self.assertTrue(self.run_cleanup(script, link=True))
                self.assertFalse(self.run_cleanup(script, link=False))


if __name__ == "__main__":
    unittest.main()
