#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_gs12_hybrid.py -- gs12's verdict, run script and post hoc launches
#
#   python3 -m unittest -v Testing/test_gs12_hybrid.py
#
# In_Situ_Vignettes/gs12_hybridReduceThenPostHoc saves a surface and a slice
# in situ and draws from them afterwards. These tests pin, without a
# gray-scott build or ParaView, that its verdict passes a right run and fails
# each kind of wrong one, that the launcher draws again from a finished run
# without touching it, and that run_local.sh makes the runs it says it makes.
#
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIGNETTE = os.path.join(ROOT, "In_Situ_Vignettes", "gs12_hybridReduceThenPostHoc")
COMMON = os.path.join(ROOT, "In_Situ_Vignettes", "common", "gs_vignette.py")
COMMIT = "ab" * 20
STEPS = (0, 10, 20)


def load():
    spec = importlib.util.spec_from_file_location(
        "gs12_validate", os.path.join(VIGNETTE, "gs12_validate.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)


class Verdict(Temp):
    """gs12_validate.py on made-up runs of a 4 x 4 x 4 grid."""

    def setUp(self):
        super(Verdict, self).setUp()
        self.gs12 = load()
        # The build check (#182) compares a run's commit with the checkout's:
        # the same made-up one here, wherever these tests run.
        found = mock.patch.object(
            self.gs12.gs_vignette, "checkout_commit", lambda *_: COMMIT
        )
        found.start()
        self.addCleanup(found.stop)

    @staticmethod
    def picture(path, shift=0):
        image = Image.new("RGB", (64, 48))
        image.putdata(
            [((x * 4 + shift) % 256, y * 5, 90) for y in range(48) for x in range(64)]
        )
        image.save(path)

    def simulation(self, name):
        run = os.path.join(self.dir, name)
        perf = os.path.join(run, "perf", "r")
        os.makedirs(os.path.join(perf, "steps"))
        meta = {
            "mpi": {"ranks": 1},
            "problem": {"steps": 21, "plotgap": 10, "L": 4},
            "git": {"commit": COMMIT},
        }
        for path, document in (("metadata", meta), ("summary", {"loop_wall_s": 9.0})):
            with open(os.path.join(perf, path + ".json"), "w") as handle:
                json.dump(document, handle)
        with open(os.path.join(perf, "steps", "node_00000.jsonl"), "w") as handle:
            for step in range(21):
                output = step % 10 == 0
                record = {
                    "rank": 0,
                    "step": step,
                    "c": {"backend_bytes": 10.0 if output else 0.0},
                    "t": {"compute_step": 0.001, "write_step": 0.01 * output},
                }
                handle.write(json.dumps(record) + "\n")
        with open(os.path.join(run, "launch.json"), "w") as handle:
            json.dump({"status": 0}, handle)
        return run

    @staticmethod
    def save(run, name, step, pieces):
        """One saved step: an index, and one file per rank."""
        base = "gs12_{0}_{1:06d}".format(name, step)
        os.makedirs(os.path.join(run, base))
        with open(os.path.join(run, base + ".vtpd"), "w") as index:
            for rank, cells in enumerate(pieces):
                part = "{0}/{0}_{1}.vtp".format(base, rank)
                index.write('<DataSet index="{0}" file="{1}"/>\n'.format(rank, part))
                with open(os.path.join(run, part), "wb") as handle:
                    handle.write(
                        b'<Piece NumberOfPoints="9"   NumberOfVerts="0"  '
                        b'NumberOfPolys="%d"   >\n\x00\xff' % cells
                    )

    def catalyst(self, name="catalyst", surface=(30, 12), slices=(8, 8)):
        run = self.simulation(name)
        for step in STEPS:
            self.save(run, "surface", step, surface)
            self.save(run, "slice", step, slices)
            for look, shift in (("same", 0), ("cutaway", 100)):
                self.picture(
                    os.path.join(run, "gs12_{0}_{1:06d}.png".format(look, step)), shift
                )
        for look, wall in (("same", 5.0), ("cutaway", 4.0)):
            self.launched(run, look, 0, wall)
        return run

    @staticmethod
    def launched(run, look, status, wall=1.0):
        path = os.path.join(run, "posthoc_{0}_launch.json".format(look))
        with open(path, "w") as handle:
            json.dump({"status": status, "wall_s": wall}, handle)

    def insitu(self, shift=0):
        run = self.simulation("insitu")
        for step in STEPS:
            self.picture(
                os.path.join(run, "gs12_insitu_{0:06d}.png".format(step)), shift
            )
        return run

    def judge(self, catalyst, insitu, *more):
        """(exit status, names of the failed assertions, results, output)."""
        out = os.path.join(self.dir, "out")
        shutil.rmtree(out, ignore_errors=True)
        argv = ["--ranks", "1", "--run", "catalyst=" + catalyst]
        argv += ["--insitu-run", insitu, "--output-dir", out, "--testing-dir", out]
        env = {"VV_BASELINE_DIR": os.path.join(self.dir, "none")}
        with mock.patch.dict(os.environ, env):
            with redirect_stdout(io.StringIO()) as said, redirect_stderr(said):
                status = self.gs12.main(argv + list(more))
        text = said.getvalue()
        with open(
            os.path.join(out, "gs12_hybridReduceThenPostHoc_results.json")
        ) as handle:
            results = json.load(handle)
        failed = [a["name"] for a in results["assertions"] if not a["passed"]]
        return status, failed, results, text

    def test_a_right_run_passes_and_shows_the_costs(self):
        run = self.catalyst()
        one = self.catalyst("one", surface=(42,), slices=(16,))
        status, failed, _, text = self.judge(
            run, self.insitu(), "--reference-run", "catalyst=" + one
        )
        self.assertEqual((status, failed), (0, []), text)
        lines = {line.split("  ")[0].split("] ")[-1]: line for line in text.split("\n")}
        # Simulation 9 s, pvbatch 5 s and then 4 s; in situ, 9 s each time.
        self.assertEqual(
            lines["start to every picture, s"].split()[-2:], ["14.00", "9.00"]
        )
        self.assertEqual(lines["then another look, s"].split()[-2:], ["4.00", "9.00"])

    def test_the_picture_must_be_the_one_drawn_in_situ(self):
        _, failed, _, _ = self.judge(self.catalyst(), self.insitu(shift=100))
        self.assertEqual(
            failed, ["the picture from the saved surface is the one drawn in situ"]
        )

    def test_cells_saved_twice_fail(self):
        # Each rank's ghost cells saved as well: no picture shows it.
        one = self.catalyst("one", surface=(42,), slices=(16,))
        run = self.catalyst(surface=(30, 14), slices=(8, 10))
        _, failed, _, _ = self.judge(
            run, self.insitu(), "--reference-run", "catalyst=" + one
        )
        self.assertEqual(len(failed), 3, failed)
        self.assertIn("catalyst: every slice covers the plane once", failed)
        for name in ("surface", "slice"):
            self.assertIn(
                "catalyst: the same number of {0} cells as the other rank count, "
                "at every step".format(name),
                failed,
            )

    def test_a_missing_step_fails(self):
        for name in ("surface", "slice"):
            with self.subTest(name=name):
                run = self.catalyst("run_" + name)
                os.remove(os.path.join(run, "gs12_{0}_000010.vtpd".format(name)))
                _, failed, _, _ = self.judge(run, self.fresh_insitu())
                self.assertEqual(
                    failed,
                    ["catalyst: a saved {0} for each output step".format(name)],
                )

    def fresh_insitu(self):
        shutil.rmtree(os.path.join(self.dir, "insitu"), ignore_errors=True)
        return self.insitu()

    def test_an_empty_surface_fails(self):
        _, failed, _, _ = self.judge(self.catalyst(surface=(0, 0)), self.insitu())
        self.assertEqual(failed, ["catalyst: the final surface is not empty"])

    def test_a_rank_s_missing_file_ends_the_verdict(self):
        run = self.catalyst()
        os.remove(os.path.join(run, "gs12_surface_000010", "gs12_surface_000010_1.vtp"))
        status, _, _, text = self.judge(run, self.insitu())
        self.assertNotEqual(status, 0)
        self.assertIn("gs12_surface_000010_1.vtp", text)

    def test_a_failed_pvbatch_fails_and_has_no_time(self):
        run = self.catalyst()
        self.launched(run, "cutaway", 1)
        _, failed, _, text = self.judge(run, self.insitu())
        self.assertEqual(
            failed,
            ["cutaway: pvbatch drew from the saved data and exited cleanly"],
        )
        row = [x for x in text.split("\n") if "then another look" in x][0]
        self.assertEqual(row.split()[-2:], ["-", "9.00"])

    def test_the_in_situ_run_s_status_counts(self):
        _, failed, _, _ = self.judge(
            self.catalyst(), self.insitu(), "--insitu-status", "7"
        )
        self.assertEqual(failed, ["insitu: simulation exited cleanly"])


class PosthocLook(Temp):
    """gs_vignette.py --posthoc-look: draw again from a finished run."""

    def setUp(self):
        super(PosthocLook, self).setUp()
        self.log = os.path.join(self.dir, "log")
        self.pvbatch = self.script("pvbatch", 'echo "$RANKS $*" >> "%s"' % self.log)
        self.binary = self.script("gray-scott", "exit 99")
        self.work = os.path.join(self.dir, "run")
        os.makedirs(self.work)
        with open(os.path.join(self.work, "saved.vtpd"), "w") as handle:
            handle.write("data")

    def script(self, name, body):
        path = os.path.join(self.dir, name)
        with open(path, "w") as handle:
            handle.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        return path

    def finished(self, status=0):
        spec = importlib.util.spec_from_file_location("gs_vignette_marker", COMMON)
        common = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(common)
        with open(os.path.join(self.work, common.RUN_MARKER), "w") as handle:
            json.dump({"pid": 0}, handle)
        with open(os.path.join(self.work, "launch.json"), "w") as handle:
            json.dump({"status": status}, handle)

    def run_look(self, look):
        return subprocess.run(
            [sys.executable, COMMON, "--vignette-dir", VIGNETTE]
            + ["--variant", "catalyst", "--ranks", "3", "--work", self.work]
            + ["--gs-bin", self.binary, "--pvbatch", self.pvbatch]
            + ["--launcher", "env RANKS={ranks}", "--posthoc-look", look],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=60,
        )

    def test_it_draws_and_leaves_the_run_as_it_is(self):
        self.finished()
        proc = self.run_look("cutaway")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        with open(self.log) as handle:
            self.assertEqual(
                handle.read().split(),
                ["3", "--force-offscreen-rendering"]
                + [os.path.join(VIGNETTE, "gs12_posthoc.py"), "--run-dir", self.work]
                + ["--look", "cutaway"],
            )
        self.assertTrue(os.path.isfile(os.path.join(self.work, "saved.vtpd")))
        with open(os.path.join(self.work, "posthoc_cutaway_launch.json")) as handle:
            self.assertEqual(json.load(handle)["status"], 0)

    def test_a_failing_pvbatch_is_reported(self):
        self.finished()
        self.pvbatch = self.script("pvbatch", "exit 4")
        self.assertEqual(self.run_look("same").returncode, 4)
        with open(os.path.join(self.work, "posthoc_same_launch.json")) as handle:
            self.assertEqual(json.load(handle)["status"], 4)

    def test_it_refuses_what_is_not_a_finished_run(self):
        self.assertIn("not a finished gs run directory", self.run_look("same").stdout)
        self.finished(status=1)
        self.assertIn("the simulation in", self.run_look("same").stdout)
        self.finished()
        for look in ("../same", "", "Same"):
            with self.subTest(look=look):
                proc = self.run_look(look)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("a name of small letters", proc.stdout)
        self.assertFalse(os.path.exists(self.log))


class RunLocal(Temp):
    """run_local.sh with a launcher and a verdict that log what they got."""

    def sweep(self, ranks, **env):
        root = os.path.join(self.dir, "tree")
        shutil.rmtree(root, ignore_errors=True)
        vignette = os.path.join(root, "gs12")
        os.makedirs(os.path.join(root, "common"))
        os.makedirs(vignette)
        shutil.copy(os.path.join(VIGNETTE, "run_local.sh"), vignette)
        log = os.path.join(self.dir, "log")
        if os.path.exists(log):
            os.remove(log)
        for path in ("common/gs_vignette.py", "gs12/gs12_validate.py"):
            with open(os.path.join(root, path), "w") as handle:
                handle.write(
                    "import json, os, sys\n"
                    "a, e = sys.argv, os.environ\n"
                    "open({0!r}, 'a').write(json.dumps(a[1:]) + '\\n')\n"
                    "simulates = '--work' in a and '--posthoc-look' not in a\n"
                    "sys.exit(int(e.get('SIM_RC', 0)) if simulates else 0)\n".format(
                        log
                    )
                )
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GS_", "VV_", "SLURM_"))
        }
        clean.update(env, RANKS=ranks, GS_PYTHON=sys.executable, GS_BIN="/b/gray-scott")
        proc = subprocess.run(
            ["bash", "./run_local.sh"],
            cwd=vignette,
            env=clean,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=60,
        )
        with open(log) as handle:
            return proc, [json.loads(line) for line in handle], vignette

    @staticmethod
    def after(call, option):
        return call[call.index(option) + 1] if option in call else None

    def test_one_run_two_looks_and_the_picture_to_compare_with(self):
        proc, calls, vignette = self.sweep("1 2")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(len(calls), 10)
        for ranks, five in (("1", calls[:5]), ("2", calls[5:])):
            runs = os.path.join(vignette, "output", "runs")
            saved = os.path.join(runs, "catalyst_np" + ranks)
            drawn = os.path.join(runs, "insitu_np" + ranks)
            self.assertEqual(
                [self.after(c, "--work") for c in five[:4]],
                [saved, saved, saved, drawn],
            )
            self.assertEqual(
                [self.after(c, "--posthoc-look") for c in five[:4]],
                [None, "same", "cutaway", None],
            )
            key, _, value = self.after(five[3], "--set").partition("=")
            self.assertEqual(key, "catalyst_script_path")
            self.assertEqual(
                json.loads(value), os.path.join(vignette, "gs12_insitu.py")
            )
            verdict = five[4]
            self.assertEqual(self.after(verdict, "--run"), "catalyst=" + saved)
            self.assertEqual(self.after(verdict, "--insitu-run"), drawn)
            self.assertEqual(self.after(verdict, "--sim-status"), "catalyst=0")
            self.assertEqual(self.after(verdict, "--insitu-status"), "0")
        self.assertIsNone(self.after(calls[4], "--reference-run"))
        self.assertEqual(
            self.after(calls[9], "--reference-run"),
            "catalyst=" + os.path.join(vignette, "output", "runs", "catalyst_np1"),
        )

    def test_a_failed_simulation_is_not_drawn_from(self):
        _, calls, _ = self.sweep("1", SIM_RC="3")
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.after(calls[2], "--sim-status"), "catalyst=3")
        self.assertEqual(self.after(calls[2], "--insitu-status"), "3")


if __name__ == "__main__":
    unittest.main()
