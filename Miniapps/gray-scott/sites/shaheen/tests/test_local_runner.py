#!/usr/bin/env python3
"""Tests for sites/kw61316/run_generator_locally.py, which runs this
generator's jobs at 64^3 on a workstation before they go to Shaheen III.

It is here, not under sites/kw61316, because a change to the generator breaks
it: on 30 Dec 2026 it stopped on options the generator had gained, and behind
that it started the 2048^3 and 4096^3 initialisations of studies it did not
know. mpirun is a stub that records its command line and draws an empty image,
or ends with FAIL_RC, FAIL_TEXT and no image for the jobs named in FAIL_JOBS
(at FAIL_NP ranks only, if that is set; the reader of two mpiruns with
READER_RC, if that is set). With BY_RANKS its image is named after
the number of ranks.
No signals are sent.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GS = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
RUNNER = os.path.join("sites", "kw61316", "run_generator_locally.py")
GENERATOR = os.path.join("sites", "shaheen", "2026-WOIV-scripts")
KNOWN = "xport_transit_mpi_steps"
# From Open MPI's own message for the known failure (30 Dec 2026).
NO_SERVER = "Reason: Underlying runtime environment does not support accept/connect"


class LocalRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vv-local-runner-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.calls = os.path.join(self.tmp, "calls.txt")
        os.makedirs(os.path.join(self.tmp, "bin"))
        os.makedirs(os.path.join(self.tmp, "aac"))
        self.stub(
            "bin/mpirun",
            f'echo "$@" lib_dir=$CATALYST_LIB_DIR >> {self.calls}\n'
            "while [ $1 != -np ]; do shift; done\n"
            'case "$PWD $2" in *"${FAIL_JOBS:-no job}"*" ${FAIL_NP:-$2}")\n'
            '  echo "$FAIL_TEXT"; [ -z "$READER_RC" ] || sleep 0.2\n'
            '  case "$3" in *reader) exit ${READER_RC:-$FAIL_RC};; esac\n'
            "  exit $FAIL_RC;; esac\n"
            ": > data/image${BY_RANKS:+$2}.png",
        )
        self.stub("aac/gray-scott", "exit 0")

    def stub(self, name, body):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as f:
            f.write("#!/bin/bash\n" + body + "\n")
        os.chmod(path, 0o755)

    def run_it(self, *flags, gs=GS, cwd=None, fail="", fail_rc=1, **stub):
        env = dict(os.environ, FAIL_JOBS=fail, FAIL_RC=str(fail_rc), **stub)
        env["PATH"] = os.path.join(self.tmp, "bin") + os.pathsep + env["PATH"]
        self.work = os.path.join(self.tmp, "work")
        cmd = [sys.executable, os.path.join(gs, RUNNER), "--ranks", "2"]
        cmd += ["--aac", os.path.join(self.tmp, "aac"), "--work", self.work]
        cmd += ["--catalyst-lib", "/nonexistent", *flags]
        return subprocess.run(
            cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=120
        )

    def started(self):
        """The run directories whose settings an mpirun was given."""
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            words = f.read().split()
        key = "--settings-file="
        return [os.path.dirname(w[len(key) :]) for w in words if w.startswith(key)]

    def test_every_job_it_runs_is_small(self):
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = [os.path.basename(d) for d in self.started()]
        self.assertEqual(
            [n for n in names if n.startswith("init_")], ["init_N0001_L64"]
        )
        # Everything it generates, in its own order; none silently left out.
        made = os.listdir(os.path.join(self.work, "np2", "results"))
        self.assertEqual(sorted(names), sorted(made))
        for part in ("paper1_", "paper2_strong_", "paper2_weak_", "xport_"):
            self.assertTrue(any(n.startswith(part) for n in names), part)
        self.assertEqual([n for n in names if n.endswith("_r01")], [])
        for d in self.started():
            with open(os.path.join(d, "settings.json")) as f:
                self.assertEqual(json.load(f)["L"], 64, d)

    def test_only_selects_jobs_by_name(self):
        r = self.run_it("--only", "strong_N0001_catalyst_render")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(
            [os.path.basename(d) for d in self.started()],
            ["init_N0001_L64", "paper2_strong_N0001_catalyst_render"],
        )

    def test_the_scripts_can_find_paraviews_plugins(self):
        """The Shaheen jobs export CATALYST_LIB_DIR; without it the isosurface
        script does not find the AcceleratedAlgorithms plugin."""
        r = self.run_it("--only", "strong_N0001_catalyst_isosurface")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.calls) as f:
            for call in f:
                self.assertIn("lib_dir=/nonexistent", call.split())
                self.assertIn("-x CATALYST_LIB_DIR ", call)

    def test_relative_build_directories(self):
        """The README's example gives relative ones; each job starts in its
        own directory."""
        builds = ("--aac", "aac", "--akc", "akc")
        r = self.run_it("--only", "render", *builds, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.calls) as f:
            words = f.read().split()
        for build, program in (
            ("aac", "gray-scott"),
            ("aac", "analysis/analysis-reader"),
            ("akc", "gray-scott"),
        ):
            self.assertIn(os.path.join(self.tmp, build, program), words)

    def test_a_known_failure_is_shown_and_does_not_fail_the_run(self):
        r = self.run_it("--only", "xport_", fail=KNOWN, FAIL_TEXT=NO_SERVER)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        shown = [x for x in r.stdout.splitlines() if x.startswith("KNOWN")]
        self.assertEqual(len(shown), 2, r.stdout)
        for line in shown:
            self.assertIn(KNOWN, line)
        self.assertIn("PASSED, except 2 known failures", r.stdout)

    def test_any_other_failure_still_fails_the_run(self):
        for why, fail, rc, text, reader_rc in (
            ("another transport", "xport_transit_rdma_steps", 1, NO_SERVER, ""),
            ("one more job", "xport_transit_mpi_", 1, NO_SERVER, ""),
            ("ends well, no image", KNOWN, 0, NO_SERVER, ""),
            ("another error", KNOWN, 1, "Unsupported backend type", ""),
            ("a crash", KNOWN, 139, NO_SERVER, ""),
            ("the reader crashes too", KNOWN, 1, NO_SERVER, "139"),
        ):
            with self.subTest(why):
                shutil.rmtree(os.path.join(self.tmp, "work"), ignore_errors=True)
                r = self.run_it(
                    *("--only", "xport_"),
                    fail=fail,
                    fail_rc=rc,
                    FAIL_TEXT=text,
                    READER_RC=reader_rc,
                )
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("FAILED", r.stdout.splitlines()[-1])

    def test_a_known_failure_leaves_out_only_its_own_rank_count(self):
        """The images of the other rank counts are still compared.

        Empty stand-ins for numpy and Pillow: the runner compares nothing
        without them, this job in CI has neither, and images whose names
        differ are reported before a pixel is read."""
        modules = os.path.join(self.tmp, "modules")
        os.makedirs(os.path.join(modules, "PIL"))
        for name in ("numpy.py", "PIL/__init__.py", "PIL/Image.py"):
            open(os.path.join(modules, name), "w").close()
        for bad in ("2", "4", "8"):
            with self.subTest(bad):
                shutil.rmtree(os.path.join(self.tmp, "work"), ignore_errors=True)
                r = self.run_it(
                    *("--only", KNOWN + "_f016_N0001_S001_ascent"),
                    *("--ranks", "2", "4", "8"),
                    fail=KNOWN,
                    FAIL_NP=bad,
                    FAIL_TEXT=NO_SERVER,
                    BY_RANKS="1",
                    PYTHONPATH=modules,
                )
                good = [n for n in ("2", "4", "8") if n != bad]
                lines = [
                    x for x in r.stdout.splitlines() if "MISSING" in x and KNOWN in x
                ]
                self.assertEqual(len(lines), 1, r.stdout + r.stderr)
                self.assertIn(f"np{good[0]} vs np{good[1]}", lines[0])
                self.assertEqual(r.returncode, 1)

    def test_a_study_it_does_not_know_stops_it_before_any_job(self):
        gs = os.path.join(self.tmp, "repo", "Miniapps", "gray-scott")
        os.makedirs(os.path.join(gs, "sites", "kw61316"))
        for name in os.listdir(GS):
            if name != "sites":
                os.symlink(os.path.join(GS, name), os.path.join(gs, name))
        shutil.copy(os.path.join(GS, RUNNER), os.path.join(gs, RUNNER))
        shutil.copytree(os.path.join(GS, GENERATOR), os.path.join(gs, GENERATOR))
        path = os.path.join(gs, GENERATOR, "generate_experiments.py")
        with open(path) as f:
            text = f.read()
        known = "in PIPE_CONFIGS:"
        self.assertEqual(text.count(known), 1)
        with open(path, "w") as f:
            f.write(text.replace(known, 'in [("new", 64, 2048, 4)]:'))
        r = self.run_it(gs=gs)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("init_N0064_L2048 (2048^3)", r.stderr)
        self.assertEqual(self.started(), [])
        self.assertTrue(glob.glob(os.path.join(self.work, "np2", "results", "init_*")))


if __name__ == "__main__":
    unittest.main()
