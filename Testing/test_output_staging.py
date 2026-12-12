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
# the timed run and move them to the vignette directory afterwards, so file
# system speed never enters a timing. Several vignettes (ex02-ex06) write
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


class Staging(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.vignette = os.path.join(self.root, "ParaView_Vignettes", "ex99_demo")
        os.makedirs(os.path.join(self.vignette, "Testing", "Baseline"))
        os.makedirs(os.path.join(self.vignette, "output"))
        self.stage = os.path.join(self.root, "node-tmp")

    def output(self, *parts):
        return os.path.join(self.vignette, "output", *parts)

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
        self.assertFalse(os.path.exists(self.stage))  # emptied and removed

    def test_a_log_the_runner_replaced_is_kept(self):
        test_suite.stage_begin(self.vignette, self.stage)
        log = os.path.join(self.vignette, "Testing", "output.log")
        os.remove(log)
        with open(log, "w") as fh:
            fh.write("written directly")
        test_suite.stage_end(self.vignette, self.stage)
        self.assertEqual(open(log).read(), "written directly")

    def test_run_staged_restores_even_when_the_run_raises(self):
        args = mock.Mock(stage_dir=self.stage)

        def boom(test_dir, run_args):
            with open(self.output("partial.png"), "w") as fh:
                fh.write("x")
            raise RuntimeError("runner crashed")

        with mock.patch.object(test_suite, "run_local_test", boom):
            with self.assertRaises(RuntimeError):
                test_suite.run_staged(self.vignette, args)
        self.assertFalse(os.path.islink(self.output()))
        self.assertTrue(os.path.isfile(self.output("partial.png")))

    def test_without_a_stage_dir_nothing_changes(self):
        args = mock.Mock(stage_dir=None)
        seen = {}

        def run(test_dir, run_args):
            seen["link"] = os.path.islink(self.output())
            return {"succeeded": True}

        with mock.patch.object(test_suite, "run_local_test", run):
            self.assertEqual(
                test_suite.run_staged(self.vignette, args), {"succeeded": True}
            )
        self.assertFalse(seen["link"])

    def test_the_option_exists(self):
        args = test_suite.build_parser().parse_args(
            ["../", "--test_type", "ParaView", "--stage-dir", "/tmp/x"]
        )
        self.assertEqual(args.stage_dir, "/tmp/x")


if __name__ == "__main__":
    unittest.main()
