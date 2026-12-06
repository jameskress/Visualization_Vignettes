#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_main_pipeline_filter.py -- which changes skip the self-hosted pipeline
#
#   python3 -m unittest -v Testing/test_main_pipeline_filter.py
#
# main.yml's "changes" job skips the image build and every suite when each
# changed file matches docs_re; anything else runs them on the shared
# self-hosted runner. Tooling with its own GitHub-hosted workflow belongs in
# docs_re. In Dec 2026 the KSL docs checker was not, and every push to its
# PRs built the image and ran the Gray-Scott tests on the shared runner (#233).
#
# Standard library only.
#
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def docs_re():
    with open(os.path.join(ROOT, ".github", "workflows", "main.yml")) as handle:
        match = re.search(r"docs_re='([^']+)'", handle.read())
    if not match:
        raise AssertionError("docs_re not found in main.yml")
    return re.compile(match.group(1))


class MainPipelineFilter(unittest.TestCase):
    def test_documentation_and_self_tested_tooling_skip_the_pipeline(self):
        docs = docs_re()
        for path in (
            "README.md",
            "ParaView_Vignettes/README.md",
            "Miniapps/gray-scott/docs/build-and-run-guide.md",
            "LICENSE",
            "Testing/ksl_docs_check.py",
            "Testing/test_ksl_docs_check.py",
            ".github/workflows/ksl-docs-check.yml",
        ):
            self.assertTrue(docs.search(path), path)

    def test_code_still_runs_the_pipeline(self):
        docs = docs_re()
        for path in (
            "Testing/run_tests.py",
            "Testing/test_suite.py",
            ".github/workflows/main.yml",
            "Dockerfile",
            "ParaView_Vignettes/ex01_pvScreenshot/ex01_pvScreenshot.py",
            "Testing/xksl_docs_check.py",
            "Testing/ksl_docs_check.pyc",
        ):
            self.assertFalse(docs.search(path), path)


if __name__ == "__main__":
    unittest.main()
