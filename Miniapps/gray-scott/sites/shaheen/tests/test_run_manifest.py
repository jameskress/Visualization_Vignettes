#!/usr/bin/env python3
"""Tests for run_manifest.py (a run's run.json).

On 29 Nov 2026 the Paper 2 sweep's mesh-index Ascent was swapped in place
twice behind one symlinked path, so ldd printed the same path for three
different libraries. The manifest must tell them apart. These tests build a
program against a library reached through a symlinked directory, swap the
link, and check that

* the path ldd prints stays the same, and the manifest's real path and
  stack id change;
* the install's build-provenance.json is found and hashed;
* an unchanged rebuild-free rerun gives the same stack id.

Needs gcc (skipped without it), like the compiled cases of
test_build_provenance.py.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_run_manifest.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "2026-WOIV-scripts", "run_manifest.py")


@unittest.skipUnless(shutil.which("gcc") and shutil.which("ldd"), "needs gcc and ldd")
class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for name, value in (("build-cce", 1), ("build-gnu", 2)):
            lib = os.path.join(self.tmp, name, "lib")
            os.makedirs(lib)
            src = os.path.join(self.tmp, name + ".c")
            with open(src, "w") as f:
                f.write("int value(void){return %d;}\n" % value)
            subprocess.check_call(
                ["gcc", "-shared", "-fPIC", "-o", os.path.join(lib, "libfake.so"), src]
            )
            with open(os.path.join(self.tmp, name, "build-provenance.json"), "w") as f:
                json.dump({"component": "fake", "compiler": name}, f)
        self.link = os.path.join(self.tmp, "install")
        os.symlink(os.path.join(self.tmp, "build-cce"), self.link)
        main = os.path.join(self.tmp, "main.c")
        with open(main, "w") as f:
            f.write("int value(void);\nint main(void){return value();}\n")
        self.exe = os.path.join(self.tmp, "prog")
        libdir = os.path.join(self.link, "lib")
        subprocess.check_call(
            [
                "gcc",
                "-o",
                self.exe,
                main,
                "-L" + libdir,
                "-lfake",
                "-Wl,-rpath," + libdir,
            ]
        )

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def manifest(self, tag):
        out = os.path.join(self.tmp, tag + ".json")
        subprocess.check_call(
            [
                sys.executable,
                SCRIPT,
                "--out",
                out,
                "--run-id",
                "r",
                "--exe",
                "sim=" + self.exe,
            ],
            stdout=subprocess.DEVNULL,
        )
        with open(out) as f:
            return json.load(f)

    def fake(self, m):
        return next(lib for lib in m["libraries"] if lib["soname"] == "libfake.so")

    def test_swap_in_place_changes_the_stack(self):
        before = self.manifest("a")
        again = self.manifest("b")
        os.remove(self.link)
        os.symlink(os.path.join(self.tmp, "build-gnu"), self.link)
        after = self.manifest("c")
        self.assertEqual(
            self.fake(before)["path"], self.fake(after)["path"]
        )  # what ldd prints
        self.assertNotEqual(self.fake(before)["realpath"], self.fake(after)["realpath"])
        self.assertEqual(before["stack"]["id"], again["stack"]["id"])
        self.assertNotEqual(before["stack"]["id"], after["stack"]["id"])

    def test_build_provenance_found(self):
        m = self.manifest("a")
        bp = self.fake(m)["build_provenance"]
        self.assertTrue(bp["path"].endswith("build-cce/build-provenance.json"))
        self.assertEqual(len(bp["sha256"]), 64)
        self.assertEqual(m["errors"], [])
        self.assertEqual(len(m["programs"]["sim"]["sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
