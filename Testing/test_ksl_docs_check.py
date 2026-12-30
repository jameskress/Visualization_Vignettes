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


try:
    import markdown_it  # noqa: F401  (comes with MyST; ksl-docs-check.yml)

    HAVE_MARKDOWN_IT = True
except ImportError:
    HAVE_MARKDOWN_IT = False


@unittest.skipUnless(HAVE_MARKDOWN_IT, "markdown-it-py not installed")
class RawHtml(unittest.TestCase):
    # CodeRabbit, #229: what is raw HTML and what is a code example is
    # decided by the parser MyST uses, not by guessing at backticks.
    def check(self, text):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        old_root = kdc.ROOT
        kdc.ROOT = root
        self.addCleanup(setattr, kdc, "ROOT", old_root)
        with open(os.path.join(root, "A.md"), "w") as handle:
            handle.write(text)
        return kdc.check_raw_html("A.md")

    def test_relative_raw_links_fail_whatever_they_resolve_to(self):
        found = self.check(
            'A <a href="./visit_overview.html">page KSL builds</a>.\n\n'
            '<a class="reference internal" href = "./guide.html">g</a>\n\n'
            '<IMG SRC="pic.png">\n\n'
            '`foo\\`<a href="./after_span.html">x</a>`\n'
        )
        self.assertEqual(len(found), 4, found)

    def test_unquoted_attributes_and_directive_bodies(self):
        # CodeRabbit, #229: unquoted values, {note} bodies (Markdown) and
        # {raw} html bodies all reach the page as raw HTML.
        found = self.check(
            "<a href=./unquoted.html>u</a>\n\n"
            '```{note}\nSee <a href="./in_note.html">this</a>.\n```\n\n'
            '```{raw} html\n<img src="in_raw.png">\n```\n'
        )
        self.assertEqual(len(found), 3, found)

    def test_lookalike_attributes_and_code_directives_pass(self):
        found = self.check(
            '<a data-href="./x.html" href="https://example.org/">e</a>\n\n'
            '<img data-src="lazy.png" src="https://example.org/x.png">\n\n'
            '```{code-block} html\n<a href="./shown.html">x</a>\n```\n\n'
            '```{raw} latex\n<a href="./latex.html">x</a>\n```\n\n'
            '```html\n<a href="./plain_fence.html">x</a>\n```\n'
        )
        self.assertEqual(found, [])

    def test_code_examples_and_absolute_links_pass(self):
        found = self.check(
            '```html\n<a href="./f.html">x</a>\n```\n\n'
            '1. Step\n\n    ```\n    <a href="./list.html">x</a>\n    ```\n\n'
            'Text\n\n    <a href="./indented.html">x</a>\n\n'
            '\\\\`<a href="./span.html">x</a>`\n\n'
            '<a href="https://example.org/">e</a> <a href="#top">t</a>\n\n'
            # CodeRabbit, #229: a comment renders no link.
            '<!-- e.g. <a href="./commented.html">example</a> -->\n\n'
            'Inline <!-- <img src="x.png"> --> comment.\n'
        )
        self.assertEqual(found, [])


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


class MainPipelineSkipsTheChecker(unittest.TestCase):
    # Dec 2026: every push to the KSL docs PRs ran the full CI pipeline (image
    # build, Gray-Scott tests) on the shared self-hosted runner, because
    # main.yml's docs-only filter knew only Markdown. The checker has its own
    # GitHub-hosted workflows (ksl-docs-check.yml, harness-tests.yml).
    def docs_re(self):
        import re

        path = os.path.join(kdc.ROOT, ".github", "workflows", "main.yml")
        with open(path, encoding="utf-8") as handle:
            match = re.search(r"docs_re='([^']+)'", handle.read())
        self.assertIsNotNone(match, "docs_re not found in main.yml")
        return re.compile(match.group(1))

    def test_the_checker_and_its_workflow_count_as_documentation(self):
        docs = self.docs_re()
        for path in (
            "Testing/ksl_docs_check.py",
            "Testing/test_ksl_docs_check.py",
            ".github/workflows/ksl-docs-check.yml",
            "Where_To_Visualize.md",
        ):
            self.assertTrue(docs.search(path), path)

    def test_the_in_situ_vignettes_run_in_their_own_workflow(self):
        # insitu-vignettes.yml builds and tests them; no job of main.yml does.
        docs = self.docs_re()
        workflow = os.path.join(
            kdc.ROOT, ".github", "workflows", "insitu-vignettes.yml"
        )
        with open(workflow, encoding="utf-8") as handle:
            text = handle.read()
        for path, trigger in (
            ("In_Situ_Vignettes/CMakeLists.txt", "In_Situ_Vignettes/CMakeLists.txt"),
            (
                "In_Situ_Vignettes/common/insitu_harness.h",
                "In_Situ_Vignettes/common/*.h",
            ),
            (
                "In_Situ_Vignettes/is00_zeroCopyAdapter/is00_validate.py",
                "In_Situ_Vignettes/is*/**",
            ),
            (
                ".github/scripts/ci_insitu_vignettes.sh",
                ".github/scripts/ci_insitu_vignettes.sh",
            ),
            (
                ".github/workflows/insitu-vignettes.yml",
                ".github/workflows/insitu-vignettes.yml",
            ),
        ):
            self.assertTrue(docs.search(path), path)
            # on push and on pull_request
            self.assertEqual(text.count("- '%s'" % trigger), 2, path)
        for path in (
            "In_Situ_Vignettes/common/gs_vignette.py",
            "In_Situ_Vignettes/gs01_catalystLive/CMakeLists.txt",
        ):
            self.assertFalse(docs.search(path), path)

    def test_other_code_still_runs_the_pipeline(self):
        docs = self.docs_re()
        for path in (
            "Testing/run_tests.py",
            "Testing/test_suite.py",
            ".github/workflows/main.yml",
            "ParaView_Vignettes/ex01_pvScreenshot/ex01_pvScreenshot.py",
            "Testing/xksl_docs_check.py",
        ):
            self.assertFalse(docs.search(path), path)


if __name__ == "__main__":
    unittest.main()
