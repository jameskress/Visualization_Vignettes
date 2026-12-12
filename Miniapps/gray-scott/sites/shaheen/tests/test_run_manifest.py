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
sys.path.insert(0, os.path.dirname(SCRIPT))
import run_manifest as rm  # noqa: E402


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

    def test_two_spellings_of_one_library_are_one_entry(self):
        m = self.manifest("a")
        lib64 = os.path.join(self.link, "lib", "..", "lib")
        exe2 = os.path.join(self.tmp, "prog2")
        subprocess.check_call(
            [
                "gcc",
                "-o",
                exe2,
                os.path.join(self.tmp, "main.c"),
                "-L" + lib64,
                "-lfake",
                "-Wl,-rpath," + lib64,
            ]
        )
        out = os.path.join(self.tmp, "two.json")
        subprocess.check_call(
            [
                sys.executable,
                SCRIPT,
                "--strict",
                "--out",
                out,
                "--run-id",
                "r",
                "--exe",
                "sim=" + self.exe,
                "--exe",
                "reader=" + exe2,
            ],
            stdout=subprocess.DEVNULL,
        )
        with open(out) as f:
            two = json.load(f)
        fakes = [lib for lib in two["libraries"] if lib["soname"] == "libfake.so"]
        self.assertEqual(len(fakes), 1)
        self.assertEqual(len(m["libraries"]), len(two["libraries"]))

    def test_odd_settings_are_recorded_not_fatal(self):
        bad = os.path.join(self.tmp, "settings.json")
        with open(bad, "w") as f:
            json.dump({"catalyst_stage": "not-a-dict", "catalyst_lib_path": None}, f)
        lst = os.path.join(self.tmp, "list.json")
        with open(lst, "w") as f:
            json.dump([1, 2], f)
        out = os.path.join(self.tmp, "s.json")
        subprocess.check_call(
            [
                sys.executable,
                SCRIPT,
                "--strict",
                "--out",
                out,
                "--run-id",
                "r",
                "--exe",
                "sim=" + self.exe,
                "--settings",
                bad,
                "--settings",
                lst,
            ],
            stdout=subprocess.DEVNULL,
        )
        with open(out) as f:
            m = json.load(f)
        self.assertEqual(len(m["settings"]), 2)
        self.assertTrue(any("not a JSON object" in e for e in m["errors"]))

    def test_exe_without_a_name_is_an_argument_error(self):
        r = subprocess.run(
            [
                sys.executable,
                SCRIPT,
                "--out",
                os.path.join(self.tmp, "x.json"),
                "--run-id",
                "r",
                "--exe",
                self.exe,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x.json")))

    # ---- CodeRabbit on #258

    def run_strict(self, *extra):
        out = os.path.join(self.tmp, "m.json")
        subprocess.check_call(
            [
                sys.executable,
                SCRIPT,
                "--strict",
                "--out",
                out,
                "--run-id",
                "r",
                "--exe",
                "sim=" + self.exe,
            ]
            + list(extra),
            stdout=subprocess.DEVNULL,
        )
        with open(out) as f:
            return json.load(f)

    def test_provenance_that_is_not_an_object(self):
        with open(
            os.path.join(self.tmp, "build-cce", "build-provenance.json"), "w"
        ) as f:
            f.write("[]")
        m = self.run_strict()
        self.assertEqual(self.fake(m)["build_provenance"]["error"], "not a JSON object")

    def test_a_symlinked_alias_is_one_library(self):
        exe2 = os.path.join(self.tmp, "prog2")
        real_lib = os.path.join(self.tmp, "build-cce", "lib")
        subprocess.check_call(
            [
                "gcc",
                "-o",
                exe2,
                os.path.join(self.tmp, "main.c"),
                "-L" + real_lib,
                "-lfake",
                "-Wl,-rpath," + real_lib,
            ]
        )
        m = self.run_strict("--exe", "reader=" + exe2)
        fakes = [lib for lib in m["libraries"] if lib["soname"] == "libfake.so"]
        self.assertEqual(len(fakes), 1)
        self.assertEqual(len(fakes[0]["aliases"]), 2)

    def test_a_missing_catalyst_dir_beside_a_present_one(self):
        paths = []
        for i, cat in enumerate((os.path.join(self.tmp, "nowhere"), self.tmp)):
            p = os.path.join(self.tmp, "s%d.json" % i)
            with open(p, "w") as f:
                json.dump({"catalyst_lib_path": cat}, f)
            paths += ["--settings", p]
        m = self.run_strict(*paths)
        self.assertEqual(len(m["settings"]), 2)
        self.assertEqual(len(m["stack"]["id"]), 16)

    def test_catalyst_path_that_is_not_a_string(self):
        p = os.path.join(self.tmp, "bad.json")
        with open(p, "w") as f:
            json.dump({"catalyst_lib_path": ["/opt/catalyst"]}, f)
        m = self.run_strict("--settings", p)
        self.assertTrue(
            any("catalyst_lib_path is not a string" in e for e in m["errors"])
        )

    def test_catalyst_implementation_swap_changes_the_stack(self):
        # catalyst_lib_path is a directory; the implementation library in it
        # is loaded at run time, so a swap there must change the stack id.
        cat = os.path.join(self.tmp, "catalyst")
        os.makedirs(cat)
        for name in ("impl-a.so", "impl-b.so"):
            with open(os.path.join(self.tmp, name), "w") as f:
                f.write(name * 10)
        link = os.path.join(cat, "libcatalyst-paraview.so")
        os.symlink(os.path.join(self.tmp, "impl-a.so"), link)
        p = os.path.join(self.tmp, "s.json")
        with open(p, "w") as f:
            json.dump({"catalyst_lib_path": cat}, f)
        a = self.run_strict("--settings", p)
        os.remove(link)
        os.symlink(os.path.join(self.tmp, "impl-b.so"), link)
        b = self.run_strict("--settings", p)
        self.assertNotEqual(a["stack"]["id"], b["stack"]["id"])
        self.assertTrue(
            b["settings"][0]["catalyst_impl"]["realpath"].endswith("impl-b.so")
        )


class LddText(unittest.TestCase):
    def test_not_found_is_not_a_path(self):
        text = (
            "\tlinux-vdso.so.1 (0x1)\n"
            "\tlibx.so => not found\n"
            "\tliby.so => /opt/y/liby.so (0x2)\n"
        )
        self.assertEqual(
            rm.parse_ldd(text),
            [("libx.so", "not found"), ("liby.so", "/opt/y/liby.so")],
        )


if __name__ == "__main__":
    unittest.main()
