#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_site_pages.py -- the landing page and gallery generator
#
#   python3 -m unittest -v Testing/test_site_pages.py
#
# Author: James Kress, <james@jameskress.com>

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import shutil
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dashboard  # noqa: E402
import site_pages  # noqa: E402

# The smallest valid PNG: one white pixel.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108020000009077"
    "53de0000000c4944415408d763f8ffff3f0005fe02fea7d6a4ea0000000049454e44ae426082"
)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def make_repo(root):
    """Two suites; ex01 has images and a per-site set, ex00 only numbers."""
    for suite, name, images in (
        ("ParaView_Vignettes", "ex00_pvQuery", []),
        ("ParaView_Vignettes", "ex01_pvScreenshot", ["ex01.png"]),
        ("VisIt_Vignettes", "ex01_visitScreenshot", ["b_0001.png", "a_0000.png"]),
        ("VisIt_Vignettes", "ex99_visitNew", ["new.jpg"]),
    ):
        base = os.path.join(root, suite, name, "Testing", "Baseline")
        os.makedirs(base)
        open(os.path.join(root, suite, name, name + ".py"), "w").close()
        open(os.path.join(base, "known_good_value.txt"), "w").close()
        for image in images:
            with open(os.path.join(base, image), "wb") as fh:
                fh.write(PNG)
    site = os.path.join(
        root, "VisIt_Vignettes", "ex01_visitScreenshot", "Testing", "Baseline", "site-a"
    )
    os.makedirs(site)
    with open(os.path.join(site, "a_0000.png"), "wb") as fh:
        fh.write(PNG)
    # A subdirectory with no image is not a site set.
    os.makedirs(os.path.join(os.path.dirname(site), "notes"))
    # Not a vignette directory.
    os.makedirs(os.path.join(root, "VisIt_Vignettes", "data", "Testing", "Baseline"))


class Baselines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        make_repo(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_set_only_sorted(self):
        found = site_pages.baselines(self.repo)
        self.assertEqual(sorted(found), [0, 1, 99])
        visit = found[1]["images"]["VisIt"]
        self.assertEqual(
            [os.path.basename(p) for p in visit], ["a_0000.png", "b_0001.png"]
        )
        self.assertEqual(found[1]["sites"], {"ParaView": 0, "VisIt": 1})
        self.assertEqual(found[0]["images"]["ParaView"], [])
        self.assertNotIn("VisIt", found[0]["dir"])

    def test_build_without_pillow(self):
        out = os.path.join(self.repo, "_site")
        with mock.patch.object(site_pages, "_preview", return_value=None):
            vignettes, images = site_pages.build(out, self.repo)
        self.assertEqual((vignettes, images), (3, 4))
        gallery = read(os.path.join(out, "gallery", "index.html"))
        # Without previews the gallery shows the full images, unsized.
        self.assertIn(
            "src='img/VisIt_Vignettes/ex01_visitScreenshot/Testing/Baseline/"
            "a_0000.png' loading='lazy'",
            gallery,
        )
        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    out,
                    "gallery",
                    "img",
                    "ParaView_Vignettes",
                    "ex01_pvScreenshot",
                    "Testing",
                    "Baseline",
                    "ex01.png",
                )
            )
        )
        self.assertIn("No baseline image.", gallery)
        self.assertIn("(+1 site-specific set)", gallery)
        # The per-site image itself is not copied.
        self.assertFalse(
            os.path.exists(
                os.path.join(
                    out,
                    "gallery",
                    "img",
                    "VisIt_Vignettes",
                    "ex01_visitScreenshot",
                    "Testing",
                    "Baseline",
                    "site-a",
                )
            )
        )
        # A vignette without a description falls back to its directory name.
        self.assertIn("ex99 ex99_visitNew</h3>", gallery)
        self.assertIn("ex99 ex99_visitNew</a>", gallery)
        landing = read(os.path.join(out, "root", "index.html"))
        self.assertIn("href='dashboard/'", landing)
        self.assertIn("href='gallery/'", landing)

    def test_gallery_order(self):
        """ParaView before VisIt, vignettes ex00 up, frames in natural order."""
        base = os.path.join(
            self.repo, "VisIt_Vignettes", "ex01_visitScreenshot", "Testing", "Baseline"
        )
        for name in ("f_10.png", "f_2.png"):
            with open(os.path.join(base, name), "wb") as fh:
                fh.write(PNG)
        out = os.path.join(self.repo, "_site")
        with mock.patch.object(site_pages, "_preview", return_value=None):
            site_pages.build(out, self.repo)
        gallery = read(os.path.join(out, "gallery", "index.html"))
        order = [
            gallery.index(marker)
            for marker in (
                "id='paraview-ex00'",
                "id='paraview-ex01'",
                "id='visit-ex01'",
                "id='visit-ex99'",
            )
        ]
        self.assertEqual(order, sorted(order))
        self.assertLess(gallery.index("f_2.png"), gallery.index("f_10.png"))
        # Each frame's caption names its vignette in the alt text.
        self.assertIn("alt='VisIt Screenshot baseline: f_2.png'", gallery)

    def test_previews_are_sized(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is not installed")
        out = os.path.join(self.repo, "_site")
        site_pages.build(out, self.repo)
        gallery = read(os.path.join(out, "gallery", "index.html"))
        self.assertIn(
            "preview/ParaView_Vignettes/ex01_pvScreenshot/Testing/Baseline/ex01.png.jpg' width='1' height='1'",
            gallery,
        )

    def test_previews_never_collide(self):
        """No preview shares a path with another preview or with an image.

        frame.png and frame.jpg share a stem; a baseline literally named
        frame.png.preview.jpg used to be overwritten by frame.png's preview.
        """
        base = os.path.join(
            self.repo, "ParaView_Vignettes", "ex01_pvScreenshot", "Testing", "Baseline"
        )
        for name in ("ex01.jpg", "ex01.png.preview.jpg"):
            with open(os.path.join(base, name), "wb") as fh:
                fh.write(PNG)
        out = os.path.join(self.repo, "_site")
        written = []

        def preview(source, target):
            written.append(target)
            return (1, 1)

        with mock.patch.object(site_pages, "_preview", side_effect=preview):
            site_pages.build(out, self.repo)
        images = {
            os.path.join(d, f)
            for d, _, files in os.walk(os.path.join(out, "gallery", "img"))
            for f in files
        }
        self.assertEqual(len(written), len(set(written)))
        self.assertEqual(set(written) & images, set())
        names = sorted(os.path.basename(t) for t in written if "ex01." in t)
        self.assertEqual(
            names, ["ex01.jpg.jpg", "ex01.png.jpg", "ex01.png.preview.jpg.jpg"]
        )

    def test_paths_are_url_encoded(self):
        base = os.path.join(
            self.repo,
            "VisIt_Vignettes",
            "ex10_visitColormapFidelity",
            "Testing",
            "Baseline",
        )
        os.makedirs(base)
        script = os.path.join(base, "..", "..", "ex10_visitColormapFidelity.py")
        open(script, "w").close()
        with open(os.path.join(base, "frame#1 a.png"), "wb") as fh:
            fh.write(PNG)
        out = os.path.join(self.repo, "_site")
        with mock.patch.object(site_pages, "_preview", return_value=None):
            site_pages.build(out, self.repo)
        gallery = read(os.path.join(out, "gallery", "index.html"))
        self.assertIn("Baseline/frame%231%20a.png'", gallery)
        # Only the caption and alt text keep the name as it is.
        self.assertNotIn("Baseline/frame#1", gallery)
        # The landing page's strip uses ex10 VisIt, so it is encoded there too.
        landing = read(os.path.join(out, "root", "index.html"))
        self.assertIn("src='gallery/img/VisIt_Vignettes/", landing)
        self.assertIn("frame%231%20a.png'", landing)

    def test_rebuild_drops_old_images(self):
        out = os.path.join(self.repo, "_site")
        stale = os.path.join(out, "gallery", "img", "gone.png")
        os.makedirs(os.path.dirname(stale))
        open(stale, "w").close()
        with mock.patch.object(site_pages, "_preview", return_value=None):
            site_pages.build(out, self.repo)
        self.assertFalse(os.path.exists(stale))

    def test_output_is_escaped(self):
        found = {
            1: {"dir": {"VisIt": "ex01_<b>"}, "images": {"VisIt": []}, "sites": {}}
        }
        page = site_pages.render_gallery(found, {})
        self.assertNotIn("ex01_<b>", page)
        self.assertIn("ex01_%3Cb%3E", page)

    def test_gallery_has_the_viewer_and_plain_links(self):
        """Each frame stays a plain link to its full-size file (works without
        JavaScript); the viewer dialog and its script come once, after main."""
        found = {
            5: {
                "dir": {"ParaView": "ex05_Time"},
                "images": {"ParaView": ["a/ex05_1.png", "a/ex05_2.png"]},
                "sites": {},
            }
        }
        placed = {
            "a/ex05_1.png": ("img/a/ex05_1.png", "preview/a/ex05_1.png.jpg", None),
            "a/ex05_2.png": ("img/a/ex05_2.png", "preview/a/ex05_2.png.jpg", None),
        }
        page = site_pages.render_gallery(found, placed)
        self.assertIn("<a href='img/a/ex05_2.png'>", page)
        self.assertEqual(page.count("id='viewer'"), 1)
        self.assertLess(page.index("</main>"), page.index("<dialog"))
        self.assertIn("ArrowRight", page)


class RealRepository(unittest.TestCase):
    def test_docs_give_the_stale_threshold_in_days(self):
        """README and ADD_YOUR_SITE state dashboard.STALE_DAYS, not an old value."""
        for name in ("README.md", "ADD_YOUR_SITE.md"):
            with open(
                os.path.join(os.path.dirname(os.path.abspath(__file__)), name),
                encoding="utf-8",
            ) as fh:
                text = " ".join(fh.read().split())
            self.assertIn("({0} days)".format(dashboard.STALE_DAYS), text, name)

    def test_every_vignette_has_a_full_pipeline_description(self):
        """Each tool's vignette says what it reads, does, writes and checks."""
        for tool in ("ParaView", "VisIt"):
            for n in site_pages.ABOUT:
                entry = dashboard.PIPELINE.get((tool, n), {})
                for key, _ in dashboard.PARTS:
                    self.assertTrue(entry.get(key), (tool, n, key))
                    # Written as shown: no automatic capitals, which
                    # would change a path such as data/noise.silo.
                    self.assertFalse(entry[key][:1].islower(), (tool, n, key))
                html = dashboard.pipeline_html(tool, n)
                self.assertEqual(html.count("<dt>"), len(dashboard.PARTS))

    def test_every_vignette_number_is_described(self):
        """A new vignette needs its line in ABOUT, or it shows a bare name."""
        found = site_pages.baselines()
        missing = sorted(set(found) - set(site_pages.ABOUT))
        self.assertEqual(missing, [], "add these to site_pages.ABOUT")


class LandingInside(unittest.TestCase):
    """The "What's inside" heading said "Sixteen vignettes in each tool" and
    its prose listed ex13 to ex15 by hand: the constant that went stale at
    ex13 (pre-review of #271, 14 Dec 2026)."""

    def found(self, numbers, visit=None):
        visit = numbers if visit is None else visit
        out = {}
        for n in sorted(set(numbers) | set(visit)):
            out[n] = {"dir": {}}
            if n in numbers:
                out[n]["dir"]["ParaView"] = "ex{0:02d}_pvX".format(n)
            if n in visit:
                out[n]["dir"]["VisIt"] = "ex{0:02d}_visitX".format(n)
        return out

    def test_ranges(self):
        self.assertEqual(
            site_pages.number_ranges([0, 1, 2, 3, 4, 5, 6, 13, 14, 15]),
            "ex00 to ex06 and ex13 to ex15",
        )
        self.assertEqual(site_pages.number_ranges([7]), "ex07")
        self.assertEqual(
            site_pages.number_ranges([0, 2, 4, 5]), "ex00, ex02 and ex04 to ex05"
        )
        self.assertEqual(site_pages.number_ranges([]), "")
        self.assertEqual(
            site_pages.inside_kinds([0, 1], []), "ex00 to ex01 show how to do a thing."
        )

    def test_heading_counts_the_repository(self):
        self.assertEqual(
            site_pages.inside_heading(self.found(range(17))),
            "Seventeen vignettes in each tool, and in situ examples",
        )
        self.assertEqual(
            site_pages.inside_heading(self.found(range(16), visit=range(15))),
            "16 ParaView and 15 VisIt vignettes, and in situ examples",
        )
        self.assertEqual(
            site_pages.inside_heading(self.found(range(3), visit=[])),
            "3 ParaView vignettes, and in situ examples",
        )
        self.assertEqual(
            site_pages.inside_heading(self.found([0])),
            "One vignette in each tool, and in situ examples",
        )

    def test_one_number_reads_as_one(self):
        self.assertEqual(
            site_pages.inside_kinds([0], [7]),
            "ex00 shows how to do a thing; ex07 checks that a thing still works "
            "and fails the suite when it changes.",
        )

    def test_the_checks_are_ex07_to_ex12(self):
        # Written out: the built-page test takes its text from the constant.
        self.assertEqual(sorted(site_pages.CHECK_NUMBERS), [7, 8, 9, 10, 11, 12])

    def test_the_in_situ_card_lists_the_catalogue(self):
        # It named is00 alone after four more were added (28 Dec 2026).
        base = os.path.join(site_pages.REPO_ROOT, "In_Situ_Vignettes")
        on_disk = {n[:4] for n in os.listdir(base) if re.match(r"(is|gs)\d\d_", n)}
        self.assertEqual({v for v, _ in site_pages.insitu_vignettes()}, on_disk)
        with open(os.path.join(self.out, "root", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        for vid in on_disk:
            self.assertIn("<code>{0}</code>".format(vid), html)
        self.assertEqual(site_pages.insitu_list([]), "")
        self.assertIn("&lt;b&gt;", site_pages.insitu_list([("is99", "<b>")]))

    def test_a_broken_catalogue_does_not_stop_the_site(self):
        # On master the records check only reports: the results and the
        # gallery must still be published (CodeRabbit on #271).
        for text in ("{not json", "[]", ""):
            with self.subTest(text=text):
                root = tempfile.mkdtemp()
                self.addCleanup(shutil.rmtree, root, True)
                repo, out = os.path.join(root, "repo"), os.path.join(root, "out")
                make_repo(repo)
                with open(os.path.join(repo, "vignettes.json"), "w") as handle:
                    handle.write(text)
                said = io.StringIO()
                with contextlib.redirect_stderr(said):
                    site_pages.build(out, repo)
                self.assertIn("vignettes.json cannot be read", said.getvalue())
                for page in ("root", "gallery"):
                    self.assertTrue(
                        os.path.isfile(os.path.join(out, page, "index.html"))
                    )

    def test_a_broken_entry_is_the_only_one_left_out(self):
        good = {"title": "Good", "tools": {"Catalyst": "In_Situ_Vignettes/is01_x"}}
        document = {"ex05": "a string", "is00": {"tools": None}, "is01": good}
        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, True)
        with open(os.path.join(repo, "vignettes.json"), "w") as handle:
            json.dump(document, handle)
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            listed = site_pages.insitu_vignettes(repo)
        self.assertEqual(listed, [("is01", "Good")])
        for vid in ("ex05", "is00"):
            self.assertIn("the entry {0} cannot be read".format(vid), said.getvalue())

    def test_the_built_page_has_no_written_in_count(self):
        with open(os.path.join(self.out, "root", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        inside = html.split("What's inside")[1].split("</section>")[0]
        found = site_pages.baselines()
        n = sum(1 for e in found.values() if "ParaView" in e["dir"])
        words = site_pages.NUMBER_WORDS
        self.assertIn(words[n] if n < len(words) else str(n), inside)
        self.assertIn(
            site_pages.number_ranges(
                [k for k in found if k not in site_pages.CHECK_NUMBERS]
            ),
            inside,
        )

    def test_a_small_repository_reads_true(self):
        # No ex07-ex12 and a number in one tool only: no empty checks card,
        # and no claim that every number, or most, is in both tools (#271 reviews).
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        make_repo(os.path.join(root, "repo"))
        site_pages.build(os.path.join(root, "out"), os.path.join(root, "repo"))
        with open(
            os.path.join(root, "out", "root", "index.html"), encoding="utf-8"
        ) as fh:
            inside = fh.read().split("What's inside")[1].split("</section>")[0]
        self.assertNotIn("Checks that it still works", inside)
        self.assertIn("A number found in both tools is the same exercise", inside)
        self.assertNotIn("Most numbers", inside)

    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        site_pages.build(cls.out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)


class LandingCounts(unittest.TestCase):
    """The landing page counted 31 vignettes, "the same 13 in each tool", when
    the repository had 16 in each and one had no recorded run (13 Dec 2026)."""

    def numbers(self, with_results):
        return {
            "with_results": set(with_results),
            "vignettes": len(set(with_results)),
            "configurations": 2,
            "sites": 1,
            "versions": {"ParaView": ["6.2.1"], "VisIt": ["3.5.0"]},
            "passing": 1,
            "failing": 0,
            "no_verdict": 0,
            "results": 1,
            "records": 1,
            "since": "2026-11",
        }

    def found(self, pv, vi):
        found = {}
        for n in range(pv):
            found.setdefault(n, {"dir": {}, "images": {}, "sites": {}})
            found[n]["dir"]["ParaView"] = "ex%02d_pvX" % n
        for n in range(vi):
            found.setdefault(n, {"dir": {}, "images": {}, "sites": {}})
            found[n]["dir"]["VisIt"] = "ex%02d_visitX" % n
        return found

    def stat(self, html):
        text = re.sub(r"<[^>]+>", " ", html)
        return re.sub(r"\s+", " ", text)

    def test_counts_come_from_the_repository_not_a_constant(self):
        found = self.found(16, 16)
        names = [d for e in found.values() for d in e["dir"].values()]
        html = self.stat(site_pages.render_landing(found, {}, self.numbers(names[:-1])))
        self.assertIn("32 vignettes, 16 in each tool", html)
        self.assertNotIn("13 in each tool", html)
        self.assertIn("1 with no recorded run yet", html)

    def test_unequal_tools_are_named(self):
        found = self.found(16, 15)
        names = [d for e in found.values() for d in e["dir"].values()]
        html = self.stat(site_pages.render_landing(found, {}, self.numbers(names)))
        self.assertIn("31 vignettes: 16 ParaView, 15 VisIt", html)
        self.assertNotIn("no recorded run yet", html)


if __name__ == "__main__":
    unittest.main()
