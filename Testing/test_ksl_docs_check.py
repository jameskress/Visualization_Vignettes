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
import shutil
import sys
import tempfile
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

    def test_a_fence_closes_only_on_its_own_kind_and_length(self):
        # A ``` inside a ~~~ block, and inside a ```` block, does not close it.
        slugs = kdc.github_slugs(
            "~~~\n```\n# not a heading\n~~~\n"
            "````md\n```\n# nor this\n```\n````\n"
            "## After\n"
        )
        self.assertEqual(slugs, {"after"})

    def test_setext_headings_and_html_anchors(self):
        slugs = kdc.github_slugs(
            "Build Steps\n===========\n\nRun It\n------\n\n---\n"
            '<a name="old-anchor"></a>\n<a id="other"></a>\n<A ID = "upper"></A>\n'
        )
        self.assertEqual(
            slugs, {"build-steps", "run-it", "old-anchor", "other", "upper"}
        )

    def test_a_heading_that_collides_with_a_generated_suffix(self):
        # github-slugger counts generated ids as taken (CodeRabbit, #229).
        self.assertEqual(
            kdc.github_slugs("# Setup\n# Setup\n# Setup-1\n"),
            {"setup", "setup-1", "setup-1-1"},
        )


class HtmlLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def check(self, body):
        path = os.path.join(self.tmp, "page.html")
        with open(path, "w") as handle:
            handle.write(body)
        return kdc.check_html(path)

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

    # Raw HTML in the Markdown reaches the built page verbatim. Sphinx's own
    # relative links name files it built; a raw relative one names nothing.
    def page(self, body):
        os.makedirs(os.path.join(self.tmp, "_images"))
        for name in ("other.html", os.path.join("_images", "shot.png")):
            open(os.path.join(self.tmp, name), "w").close()
        return self.check(
            '<a href="../../index.html">nav</a>'
            '<div class="body" role="main"><div>%s</div></div>'
            '<a href="genindex.html">footer</a>' % body
        )

    def test_a_relative_raw_link_or_image_in_the_body_fails(self):
        found = self.page(
            '<a href="./Special_Use_Cases/">guide</a><img src="pic.png">'
            # CodeRabbit, #229: a class does not make a raw link Sphinx's.
            '<a class="reference internal" href="./guide.html">guide</a>'
        )
        self.assertEqual(len(found), 3, found)
        self.assertTrue(any("Special_Use_Cases" in p for p in found), found)

    def test_sphinx_links_absolute_links_and_page_chrome_pass(self):
        self.assertEqual(
            self.page(
                '<a class="reference internal" href="other.html#x">o</a>'
                '<a class="headerlink" href="#x">#</a><span id="x"></span>'
                '<a href="https://example.org/">e</a><a href="mailto:a@b">m</a>'
                '<img alt="" src="_images/shot.png">'
                '<img src="https://example.org/x.png">'
            ),
            [],
        )


class RepoLinks(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        old_root = kdc.ROOT
        kdc.ROOT = self.root
        self.addCleanup(setattr, kdc, "ROOT", old_root)

    def check(self, text, name="A.md"):
        with open(os.path.join(self.root, name), "w") as handle:
            handle.write(text % {"url": kdc.REPO_URL})
        return kdc.check_repo_links(name)

    def test_a_missing_file_and_a_missing_heading_fail(self):
        found = self.check(
            "## Real Heading\n"
            "[ok](%(url)s/blob/master/A.md#real-heading)\n"
            "[bad anchor](%(url)s/blob/master/A.md#gone)\n"
            "[bad file](%(url)s/tree/master/Nowhere)\n"
        )
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any("#gone" in p for p in found))
        self.assertTrue(any("Nowhere" in p for p in found))

    def test_a_percent_encoded_path_is_decoded(self):
        os.mkdir(os.path.join(self.root, "Some Dir"))
        open(os.path.join(self.root, "Some Dir", "B.md"), "w").close()
        self.assertEqual(self.check("[b](%(url)s/blob/master/Some%%20Dir/B.md)\n"), [])

    def test_a_query_is_not_part_of_the_path(self):
        found = self.check(
            "## Top\n[a](%(url)s/blob/master/A.md?plain=1)\n"
            "[b](%(url)s/blob/master/A.md?plain=1#top)\n"
            "[c](%(url)s/blob/master/A.md?plain=1#gone)\n"
        )
        self.assertEqual(len(found), 1, found)
        self.assertIn("#gone", found[0])


if __name__ == "__main__":
    unittest.main()
