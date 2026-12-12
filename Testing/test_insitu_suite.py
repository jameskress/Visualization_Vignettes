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
        build = test_suite.build_identity({"command": []}, args)
        self.assertEqual(build["tool"], "insitu")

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


if __name__ == "__main__":
    unittest.main()
