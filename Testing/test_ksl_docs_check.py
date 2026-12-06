#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_ksl_docs_check.py -- the link rules of ksl_docs_check.py
#
#   python3 -m unittest -v Testing/test_ksl_docs_check.py
#
# ksl_docs_check.py itself needs Sphinx and MyST and runs in its own workflow
# (ksl-docs-check.yml). These tests cover the parts that need neither: how
# GitHub names heading anchors, and how the built HTML is read, so a change
# there cannot quietly turn the check into one that passes everything.
#
# Standard library only, so it runs on a bare runner.
#
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ksl_docs_check as kdc  # noqa: E402


class GitHubSlugs(unittest.TestCase):
    def test_the_headings_that_broke_on_the_ksl_page(self):
        # The two forms docutils names differently (Dec 2026 live page).
        slugs = kdc.github_slugs(
            "### Generic / Local Setup\n"
            "### 1. Custom Python Environments\n"
            "### Client Installation & Prerequisites\n"
        )
        self.assertIn("generic--local-setup", slugs)
        self.assertIn("1-custom-python-environments", slugs)
        self.assertIn("client-installation--prerequisites", slugs)

    def test_formatting_is_dropped_and_repeats_are_numbered(self):
        slugs = kdc.github_slugs(
            "#### **For Shaheen III**\n## `pvbatch` vs. `pvpython`\n## Setup\n## Setup\n"
        )
        self.assertEqual(
            slugs, {"for-shaheen-iii", "pvbatch-vs-pvpython", "setup", "setup-1"}
        )

    def test_comments_in_code_blocks_are_not_headings(self):
        slugs = kdc.github_slugs("```bash\n# Load ParaView\n```\n# Real\n")
        self.assertEqual(slugs, {"real"})


class HtmlLinks(unittest.TestCase):
    def check(self, body):
        path = os.path.join(self.tmp, "page.html")
        with open(path, "w") as handle:
            handle.write(body)
        return kdc.check_html(path)

    def setUp(self):
        import tempfile

        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp)

    def test_a_link_to_an_existing_id_passes(self):
        self.assertEqual(self.check('<h2 id="setup">S</h2><a href="#setup">x</a>'), [])

    def test_a_link_to_a_missing_id_fails(self):
        found = self.check(
            '<h2 id="generic-local-setup">S</h2>'
            '<a href="#generic--local-setup">x</a>'
        )
        self.assertEqual(len(found), 1)
        self.assertIn("generic--local-setup", found[0])

    def test_an_unresolved_myst_xref_fails_with_its_text(self):
        found = self.check(
            '<a class="reference internal" href="#README.md">'
            '<span class="xref myst">Main <span class="pre">README</span></span></a>'
        )
        self.assertTrue(any("Main README" in p for p in found), found)


class RepoLinks(unittest.TestCase):
    def test_a_missing_file_and_a_missing_heading_fail(self):
        import tempfile

        root = tempfile.mkdtemp()
        old_root = kdc.ROOT
        try:
            kdc.ROOT = root
            with open(os.path.join(root, "A.md"), "w") as handle:
                handle.write(
                    "## Real Heading\n"
                    "[ok](%s/blob/master/A.md#real-heading)\n"
                    "[bad anchor](%s/blob/master/A.md#gone)\n"
                    "[bad file](%s/tree/master/Nowhere)\n" % ((kdc.REPO_URL,) * 3)
                )
            found = kdc.check_repo_links("A.md")
        finally:
            kdc.ROOT = old_root
            import shutil

            shutil.rmtree(root)
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any("#gone" in p for p in found))
        self.assertTrue(any("Nowhere" in p for p in found))


if __name__ == "__main__":
    unittest.main()
