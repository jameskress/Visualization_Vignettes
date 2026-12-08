#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_results_document.py -- the runner reads only the vignette's verdict
#
# run_tests.py takes the vignette's verdict from the fresh *_results.json in
# its testing directory. test_suite.py writes image, text and CSV comparison
# lists there too, with the same suffix. On 7 Dec 2026 two Ibex jobs shared a
# clone, one wrote image_comparison_results.json during the other's run, and
# the runner crashed reading that list as the verdict ('list' object has no
# attribute 'get') while the suite still printed a pass.
#
# Author: James Kress, <james@jameskress.com>

import json
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import run_tests  # noqa: E402


class FreshResultsDocument(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.started = time.time() - 5

    def write(self, name, document):
        with open(os.path.join(self.dir, name), "w") as handle:
            json.dump(document, handle)

    def test_the_vignettes_document_is_read(self):
        self.write("ex15_x_results.json", {"status": "ok"})
        self.assertEqual(
            run_tests._fresh_results_document(self.dir, self.started),
            {"status": "ok"},
        )

    def test_a_fresh_suite_comparison_list_is_not_the_verdict(self):
        self.write("ex15_x_results.json", {"status": "ok"})
        self.write("image_comparison_results.json", [{"status": "SAME"}])
        self.write("csv_comparison_results.json", [{"status": "PASS"}])
        self.assertEqual(
            run_tests._fresh_results_document(self.dir, self.started),
            {"status": "ok"},
        )

    def test_a_document_that_is_not_an_object_is_ignored(self):
        self.write("zz_results.json", ["not", "a", "verdict"])
        self.assertIsNone(run_tests._fresh_results_document(self.dir, self.started))

    def test_a_stale_document_is_ignored(self):
        self.write("ex15_x_results.json", {"status": "ok"})
        old = time.time() - 3600
        os.utime(os.path.join(self.dir, "ex15_x_results.json"), (old, old))
        self.assertIsNone(run_tests._fresh_results_document(self.dir, self.started))


if __name__ == "__main__":
    unittest.main()
