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
import csv
import importlib.util
import io
import json
import os
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import types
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
MB = 1000000
AS_IN_SITU = (
    "at every step, the picture from the saved surface is the one drawn in situ"
)


def load():
    spec = importlib.util.spec_from_file_location(
        "gs12_validate", os.path.join(VIGNETTE, "gs12_validate.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Temp(unittest.TestCase):
    def setUp(self):
        # GS_OUTPUT may hold what glob reads as a pattern: every test runs there.
        self.dir = tempfile.mkdtemp(suffix="[x]")
        self.addCleanup(shutil.rmtree, self.dir)


class Verdict(Temp):
    """gs12_validate.py on made-up runs of a 100 x 100 x 100 grid."""

    def setUp(self):
        super(Verdict, self).setUp()
        self.baselines = os.path.join(self.dir, "none")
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

    def simulation(self, name, write=0.01):
        run = os.path.join(self.dir, name)
        perf = os.path.join(run, "perf", "r")
        os.makedirs(os.path.join(perf, "steps"))
        meta = {
            "mpi": {"ranks": 1},
            "problem": {"steps": 21, "plotgap": 10, "L": 100},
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
                    "t": {"compute_step": 0.001, "write_step": write * output},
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

    def catalyst(self, name="catalyst", surface=(30, 12), slices=(5000, 5000)):
        run = self.simulation(name)
        for step in STEPS:
            self.save(run, "surface", step, surface)
            self.save(run, "slice", step, slices)
            for look, shift in (("same", 0), ("cutaway", 100)):
                self.picture(
                    os.path.join(run, "gs12_{0}_{1:06d}.png".format(look, step)),
                    shift + step,
                )
        for look, wall in (("same", 5.0), ("cutaway", 4.0)):
            self.launched(run, look, 0, wall)
        return run

    @staticmethod
    def launched(run, look, status, wall=1.0, ranks=1):
        path = os.path.join(run, "posthoc_{0}_launch.json".format(look))
        with open(path, "w") as handle:
            json.dump({"status": status, "wall_s": wall, "ranks": ranks}, handle)

    def insitu(self, shift=0):
        run = self.simulation("insitu", write=0.02)
        for step in STEPS:
            self.picture(
                os.path.join(run, "gs12_insitu_{0:06d}.png".format(step)), shift + step
            )
        return run

    @staticmethod
    def grow(path, size):
        """Make a file `size` bytes longer."""
        with open(path, "ab") as handle:
            handle.write(b"\0" * size)

    @staticmethod
    def row(text, label):
        """The two numbers of one row of the cost table."""
        return [x for x in text.split("\n") if label in x][0].split()[-2:]

    def judge(self, catalyst, insitu, *more):
        """(exit status, names of the failed assertions, results, output)."""
        out = os.path.join(self.dir, "out")
        shutil.rmtree(out, ignore_errors=True)
        argv = ["--ranks", "1", "--run", "catalyst=" + catalyst]
        argv += ["--insitu-run", insitu, "--output-dir", out, "--testing-dir", out]
        env = {"VV_BASELINE_DIR": self.baselines}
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
        run, insitu = self.catalyst(), self.insitu()
        one = self.catalyst("one", surface=(42,), slices=(10000,))
        # 3 MB of surface, 2 MB of slice, 1 MB of pictures drawn in situ.
        self.grow(
            os.path.join(run, "gs12_surface_000010/gs12_surface_000010_0.vtp"), 3 * MB
        )
        self.grow(
            os.path.join(run, "gs12_slice_000020/gs12_slice_000020_1.vtp"), 2 * MB
        )
        self.grow(os.path.join(insitu, "gs12_insitu_000010.png"), MB)
        status, failed, _, text = self.judge(
            run, insitu, "--reference-run", "catalyst=" + one
        )
        self.assertEqual((status, failed), (0, []), text)
        self.assertEqual(self.row(text, "written during the run"), ["5.0", "1.0"])
        self.assertEqual(self.row(text, "output calls"), ["0.03", "0.06"])
        # Simulation 9 s, pvbatch 5 s and then 4 s; in situ, 9 s each time.
        self.assertEqual(self.row(text, "start to every picture"), ["14.00", "9.00"])
        self.assertEqual(self.row(text, "then another look"), ["4.00", "9.00"])
        # 100^3 points x 2 values x 8 bytes x 3 steps.
        self.assertIn("(surface 3.0, slice 2.0)", text)
        self.assertIn("at the same 3 steps are 48.0 MB", text)
        name = "gs12_hybridReduceThenPostHoc_insitu_timing.csv"
        with open(os.path.join(self.dir, "out", name)) as handle:
            written = [int(row["bytes_written"]) for row in csv.DictReader(handle)]
        self.assertEqual([round(n / MB) for n in written], [5, 1])

    def test_every_picture_must_be_the_one_drawn_in_situ(self):
        _, failed, _, _ = self.judge(self.catalyst(), self.insitu(shift=100))
        self.assertEqual(failed, [AS_IN_SITU])

    def test_one_early_picture_that_differs_fails(self):
        run = self.catalyst()
        self.picture(os.path.join(run, "gs12_same_000010.png"), 100)
        _, failed, _, text = self.judge(run, self.insitu())
        self.assertEqual(failed, [AS_IN_SITU])
        self.assertIn("steps that differ: 10:", text)

    def test_one_step_drawn_for_all_fails_in_either_look(self):
        for look, more in (("same", [AS_IN_SITU]), ("cutaway", [])):
            with self.subTest(look=look):
                run = self.catalyst("run_" + look)
                last = os.path.join(run, "gs12_{0}_000020.png".format(look))
                for step in (0, 10):
                    shutil.copy(
                        last, last.replace("000020", "0000{0:02d}".format(step))
                    )
                _, failed, _, _ = self.judge(run, self.fresh_insitu())
                own = look + ": every step has a picture of its own"
                self.assertEqual(failed, [own] + more)

    def test_a_missing_picture_fails(self):
        for look, more in (("same", [AS_IN_SITU]), ("cutaway", [])):
            with self.subTest(look=look):
                run = self.catalyst("run_" + look)
                os.remove(os.path.join(run, "gs12_{0}_000010.png".format(look)))
                _, failed, _, _ = self.judge(run, self.fresh_insitu())
                images = [
                    look + ": one image per output step",
                    look + ": an image for each output step",
                ]
                self.assertEqual(failed, images + more)
        insitu = self.fresh_insitu()
        os.remove(os.path.join(insitu, "gs12_insitu_000010.png"))
        _, failed, _, _ = self.judge(self.catalyst(), insitu)
        self.assertEqual(
            failed,
            [
                "insitu: one image per output step",
                "insitu: an image for each output step",
                AS_IN_SITU,
            ],
        )

    def test_final_pictures_match_the_first_rank_count_s(self):
        one = self.catalyst("one")
        for look in ("same", "cutaway"):
            self.picture(os.path.join(one, "gs12_{0}_000020.png".format(look)), 60)
        _, failed, _, _ = self.judge(
            self.catalyst(), self.insitu(), "--reference-run", "catalyst=" + one
        )
        self.assertEqual(
            failed,
            [
                look + ": final image matches the other rank count"
                for look in ("same", "cutaway")
            ],
        )

    def test_the_cells_of_an_early_step_are_compared_too(self):
        one = self.catalyst("one")
        path = "gs12_surface_000010/gs12_surface_000010_0.vtp"
        with open(os.path.join(one, path), "wb") as handle:
            handle.write(b'<Piece NumberOfPolys="31">')
        _, failed, _, _ = self.judge(
            self.catalyst(), self.insitu(), "--reference-run", "catalyst=" + one
        )
        self.assertEqual(
            failed,
            [
                "catalyst: the same number of surface cells as the other rank "
                "count, at every step"
            ],
        )

    def test_a_file_that_does_not_say_its_cells_ends_the_verdict(self):
        run = self.catalyst()
        path = "gs12_slice_000010/gs12_slice_000010_0.vtp"
        with open(os.path.join(run, path), "wb") as handle:
            handle.write(b"<VTKFile>")
        status, _, _, text = self.judge(run, self.insitu())
        self.assertNotEqual(status, 0)
        self.assertIn("does not say how many cells", text)

    def test_cells_saved_twice_fail(self):
        # Each rank's ghost cells saved as well: no picture shows it.
        one = self.catalyst("one", surface=(42,), slices=(10000,))
        run = self.catalyst(surface=(30, 14), slices=(5000, 5010))
        _, failed, _, _ = self.judge(
            run, self.insitu(), "--reference-run", "catalyst=" + one
        )
        self.assertEqual(len(failed), 3, failed)
        self.assertIn(
            "catalyst: every slice has one cell per grid cell of the plane", failed
        )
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
        self.assertEqual(self.row(text, "then another look"), ["-", "9.00"])
        self.assertIn("catalyst/posthoc_cutaway.log", text)

    def test_a_refused_look_says_so_and_is_not_judged_by_an_earlier_one(self):
        # A refused redraw keeps the record and the pictures of the last one.
        run = self.catalyst()
        more = ["--look-status", "same=0", "--look-status", "cutaway=78"]
        for kept in (True, False):
            if not kept:
                os.remove(os.path.join(run, "posthoc_cutaway_launch.json"))
            with self.subTest(record_kept=kept):
                _, failed, results, text = self.judge(run, self.fresh_insitu(), *more)
                self.assertEqual(
                    failed,
                    ["cutaway: pvbatch drew from the saved data and exited cleanly"],
                )
                self.assertIn("the launch was refused", text)
                self.assertEqual(self.row(text, "then another look"), ["-", "9.00"])
                self.assertEqual(
                    [a for a in results["assertions"] if a["name"][:8] == "cutaway:"],
                    [a for a in results["assertions"] if not a["passed"]],
                )
                name = "gs12_hybridReduceThenPostHoc_cutaway.png"
                self.assertFalse(os.path.exists(os.path.join(self.dir, "out", name)))

    def test_a_refused_first_look_is_not_compared_with_the_in_situ_one(self):
        run = self.catalyst()
        more = ["--look-status", "same=78"]
        _, failed, _, text = self.judge(run, self.insitu(), *more)
        self.assertEqual(
            failed,
            ["same: pvbatch drew from the saved data and exited cleanly", AS_IN_SITU],
        )
        self.assertEqual(self.row(text, "start to every picture"), ["-", "9.00"])

    def test_the_status_run_local_saw_counts_beside_the_record(self):
        # The launcher was stopped after pvbatch had left its record, say.
        run = self.catalyst()
        _, failed, _, text = self.judge(
            run, self.insitu(), "--look-status", "cutaway=143"
        )
        self.assertEqual(
            failed, ["cutaway: pvbatch drew from the saved data and exited cleanly"]
        )
        self.assertIn("exit status 143", text)
        self.assertEqual(self.row(text, "then another look"), ["-", "9.00"])

    def test_the_final_pictures_are_compared_with_the_vignette_s_baselines(self):
        # Without VV_BASELINE_DIR, those beside the vignette's scripts.
        self.baselines = ""
        self.gs12.HERE = os.path.join(self.dir, "gs12")
        blessed = os.path.join(self.gs12.HERE, "Testing", "Baseline")
        os.makedirs(blessed)
        name = os.path.join(blessed, "gs12_hybridReduceThenPostHoc_{0}.png")
        self.picture(name.format("same"), 20)
        self.picture(name.format("cutaway"), 120)
        run = self.catalyst()
        _, failed, results, _ = self.judge(run, self.insitu())
        self.assertEqual(failed, [])
        done = [a["name"] for a in results["assertions"]]
        for look in ("same", "cutaway"):
            self.assertIn(look + ": final image matches the baseline", done)
            self.picture(name.format(look), 200)
            _, failed, _, _ = self.judge(run, self.fresh_insitu())
            self.assertIn(look + ": final image matches the baseline", failed)

    def test_a_look_never_drawn_fails(self):
        run = self.catalyst()
        os.remove(os.path.join(run, "posthoc_cutaway_launch.json"))
        _, failed, _, text = self.judge(run, self.insitu())
        self.assertEqual(
            failed, ["cutaway: pvbatch drew from the saved data and exited cleanly"]
        )
        self.assertIn("pvbatch did not run", text)

    def test_a_redraw_on_other_ranks_has_no_time(self):
        run = self.catalyst()
        self.launched(run, "cutaway", 0, 4.0, ranks=2)
        status, _, _, text = self.judge(run, self.insitu())
        self.assertEqual(status, 0, text)
        self.assertEqual(self.row(text, "then another look"), ["-", "9.00"])
        self.assertIn("cutaway: drawn again on 2 rank(s), not on the run's 1", text)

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

    # The pid of the launch that finished: above every one Linux gives out.
    GONE = 2**22 + 1

    def finished(self, status=0, pid=GONE, vignette=os.path.basename(VIGNETTE)):
        spec = importlib.util.spec_from_file_location("gs_vignette_marker", COMMON)
        common = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(common)
        with open(os.path.join(self.work, common.RUN_MARKER), "w") as handle:
            marker = {"pid": pid, "host": socket.gethostname(), "vignette": vignette}
            json.dump(marker, handle)
        with open(os.path.join(self.work, "launch.json"), "w") as handle:
            json.dump({"status": status}, handle)

    def run_look(self, look, *more):
        return subprocess.run(
            [sys.executable, COMMON, "--vignette-dir", VIGNETTE]
            + ["--variant", "catalyst", "--ranks", "3", "--work", self.work]
            + ["--gs-bin", self.binary, "--pvbatch", self.pvbatch]
            + ["--launcher", "env RANKS={ranks}", "--posthoc-look", look]
            + list(more),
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
            record = json.load(handle)
        self.assertEqual((record["status"], record["ranks"]), (0, 3))
        # Where the verdict sends a reader when pvbatch failed.
        self.assertTrue(os.path.isfile(os.path.join(self.work, "posthoc_cutaway.log")))

    def test_a_killed_redraw_leaves_no_record_of_the_one_before(self):
        self.finished()
        record = os.path.join(self.work, "posthoc_same_launch.json")
        self.assertEqual(self.run_look("same").returncode, 0)
        self.assertTrue(os.path.exists(record))
        # What a launch killed here would leave behind.
        self.pvbatch = self.script("pvbatch", "ls -A > '%s'" % self.log)
        os.remove(self.log)
        self.assertEqual(self.run_look("same").returncode, 0)
        with open(self.log) as handle:
            seen = handle.read().split()
        self.assertIn("saved.vtpd", seen)
        self.assertNotIn("posthoc_same_launch.json", seen)

    def test_a_refused_redraw_keeps_the_record_of_the_one_before(self):
        self.finished()
        self.assertEqual(self.run_look("same").returncode, 0)
        record = os.path.join(self.work, "posthoc_same_launch.json")
        for more in (["--pvbatch", "/none/pvbatch"], ["--launcher", "/none/srun"]):
            with self.subTest(refused=more[0]):
                self.assertEqual(self.run_look("same", *more).returncode, 78)
                self.assertTrue(os.path.isfile(record))

    def test_a_run_to_be_drawn_from_is_not_started_without_pvbatch(self):
        # The last run is still there, and so is the time of a simulation.
        self.finished()
        command = [sys.executable, COMMON, "--vignette-dir", VIGNETTE]
        command += ["--variant", "catalyst", "--ranks", "1", "--work", self.work]
        command += ["--gs-bin", self.script("gray-scott", "touch '%s'" % self.log)]
        command += ["--catalyst-lib", self.dir, "--launcher", "env"]
        kept = os.path.join(self.work, "saved.vtpd")
        for more, status in (
            (["--needs-pvbatch", "--pvbatch", "/none/pvbatch"], 78),
            (["--needs-pvbatch", "--pvbatch", self.pvbatch], 0),
        ):
            with self.subTest(status=status):
                proc = subprocess.run(
                    command + more,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    universal_newlines=True,
                    timeout=60,
                )
                self.assertEqual(proc.returncode, status, proc.stdout)
                self.assertEqual(os.path.exists(kept), status == 78)
                self.assertEqual(os.path.exists(self.log), status == 0)

    def test_the_run_is_marked_as_in_use_while_it_is_drawn(self):
        self.finished()
        self.pvbatch = self.script("pvbatch", "cat .gs_vignette_run > '%s'" % self.log)
        self.assertEqual(self.run_look("same").returncode, 0)
        with open(self.log) as handle:
            self.assertGreater(json.load(handle)["pid"], 1)

    def test_a_run_another_launch_is_using_is_left_alone(self):
        # The owner: a process whose command line names gs_vignette.
        owner = subprocess.Popen(
            [sys.executable, "-c", "input()", "gs_vignette"], stdin=subprocess.PIPE
        )
        try:
            self.finished(pid=owner.pid)
            redraw = self.run_look("same")
            launch = subprocess.run(
                [sys.executable, COMMON, "--vignette-dir", VIGNETTE]
                + ["--variant", "catalyst", "--work", self.work]
                + ["--gs-bin", self.binary, "--catalyst-lib", self.dir]
                # The default is mpiexec, which not every machine has.
                + ["--launcher", "env"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                timeout=60,
            )
        finally:
            owner.communicate(b"\n")
        for proc, refused in (
            (redraw, "refusing to draw in it"),
            (launch, "refusing to delete its evidence"),
        ):
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(refused, proc.stdout)
        # Another directory would hold nothing to draw from.
        self.assertNotIn("GS_OUTPUT", redraw.stdout)
        self.assertIn("GS_OUTPUT", launch.stdout)
        self.assertFalse(os.path.exists(self.log))
        self.assertTrue(os.path.exists(os.path.join(self.work, "saved.vtpd")))

    def test_another_vignette_s_run_is_not_drawn_in(self):
        self.finished(vignette="gs02_postHocVsInSitu")
        proc = self.run_look("same")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("is a run of gs02_postHocVsInSitu", proc.stdout)
        self.assertFalse(os.path.exists(self.log))

    def test_settings_cannot_be_changed_for_a_redraw(self):
        self.finished()
        proc = self.run_look("same", "--set", "L=64")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("runs no simulation", proc.stdout)
        self.assertFalse(os.path.exists(self.log))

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
                self.assertEqual(proc.returncode, 78)  # a refused launch
                self.assertIn("a name of small letters", proc.stdout)
        self.assertFalse(os.path.exists(self.log))


class Scripts(Temp):
    """What the ParaView scripts ask for. The filters themselves run only with
    ParaView, on every site: the verdict's cell counts check them there."""

    def setUp(self):
        super(Scripts, self).setUp()
        self.simple, self.look = mock.MagicMock(), mock.MagicMock()
        self.look.LOOKS = {"same": mock.Mock(), "cutaway": mock.Mock()}
        self.simple.CreateExtractor.side_effect = self.extractor
        self.extractors = {}

    def extractor(self, kind, data, registrationName):
        made = types.SimpleNamespace(
            kind=kind, data=data, Trigger=None, Writer=types.SimpleNamespace()
        )
        self.extractors[registrationName] = made
        return made

    def run_script(self, name, *argv):
        """Run a script of the vignette with stand-ins for ParaView (and for
        gs12_look, unless it is the script). Returns its variables."""
        stubs = {"paraview": mock.MagicMock(), "paraview.simple": self.simple}
        stubs["gs12_look"] = self.look
        with mock.patch.dict(sys.modules, stubs), mock.patch.object(
            sys, "argv", [name] + list(argv)
        ), mock.patch.object(sys, "path", list(sys.path)):
            return runpy.run_path(os.path.join(VIGNETTE, name))

    def in_situ(self, name):
        """{name: extractor} of a Catalyst script, whose files go to the run
        directory at every step."""
        variables = self.run_script(name)
        # Catalyst looks for this name, and only warns when it is not there.
        self.assertIn("options", variables)
        self.assertEqual(variables["options"].ExtractsOutputDirectory, ".")
        for made in self.extractors.values():
            self.assertEqual(made.Trigger, "TimeStep")
        return self.extractors

    def touch(self, name):
        open(os.path.join(self.dir, name), "w").close()

    def test_the_settings_are_the_ones_the_readme_describes(self):
        with open(os.path.join(VIGNETTE, "gs12_catalyst.json")) as handle:
            settings = json.load(handle)
        self.assertEqual(
            [settings[key] for key in ("L", "steps", "plotgap", "output_type")],
            [128, 1000, 100, "catalyst_insitu"],
        )

    def test_what_is_saved_in_situ_is_drawn_and_judged(self):
        made = self.in_situ("gs12_catalyst.py")
        self.assertEqual(sorted(made), ["slice", "surface"])
        # Without the ghost cells, which would be saved twice.
        self.assertEqual(
            self.look.owned.call_args_list,
            [
                mock.call(self.look.surface.return_value),
                mock.call(self.look.cut.return_value),
            ],
        )
        files = {}
        for name, saved in made.items():
            self.assertEqual(saved.kind, "VTPD")
            self.assertIs(saved.data, self.look.owned.return_value)
            files[name] = [
                os.path.join(self.dir, saved.Writer.FileName.format(timestep=step))
                for step in (900, 1000)
            ]
            for path in files[name]:
                self.touch(path)
            self.assertEqual(load().saved_files(self.dir, name), files[name])
        self.simple.OpenDataFile.side_effect = lambda paths: types.SimpleNamespace(
            files=paths, TimestepValues=range(len(paths))
        )
        self.simple.SaveScreenshot.side_effect = lambda path, *_, **__: self.touch(path)
        self.run_script("gs12_posthoc.py", "--run-dir", self.dir, "--look", "cutaway")
        (surface, plane), _ = self.look.LOOKS["cutaway"].call_args
        self.assertEqual(
            (surface.files, plane.files), (files["surface"], files["slice"])
        )
        self.look.LOOKS["same"].assert_not_called()
        drawn = load().gs_vignette.sorted_images(self.dir, "gs12_cutaway_*.png")
        self.assertEqual(
            [os.path.basename(path) for path in drawn],
            ["gs12_cutaway_000900.png", "gs12_cutaway_001000.png"],
        )

    def test_the_picture_to_compare_with_is_the_same_look(self):
        made = self.in_situ("gs12_insitu.py")
        self.look.draw_same.assert_called_once_with(self.look.surface.return_value)
        self.assertEqual([m.kind for m in made.values()], ["PNG"])
        self.assertIs(made["png"].data, self.look.draw_same.return_value)
        self.touch(made["png"].Writer.FileName.format(timestep=900))
        found = load().gs_vignette.sorted_images(self.dir, "gs12_insitu_*.png")
        self.assertEqual(len(found), 1)

    def test_the_filters_and_their_values(self):
        look = self.run_script("gs12_look.py")
        contour = look["surface"]("grid")
        # Ghost cells on every side first, or the surface has gaps.
        self.simple.GhostCells.assert_called_once_with(Input="grid")
        self.assertIs(
            self.simple.Contour.call_args[1]["Input"],
            self.simple.GhostCells.return_value,
        )
        self.assertEqual(
            (contour.ContourBy, contour.Isosurfaces), (["POINTS", "v"], [0.2])
        )
        # Giving SliceType a name makes ParaView set up that kind of plane.
        kind = types.SimpleNamespace()
        of_a_kind = property(lambda _: kind, lambda _, name: setattr(kind, "is_", name))
        self.simple.Slice.return_value = type("Slice", (), {"SliceType": of_a_kind})()
        plane = look["cut"]("grid")
        self.assertEqual(kind.is_, "Plane")
        self.assertEqual(plane.SliceType.Origin, [6.35, 6.35, 6.35])
        self.assertEqual(plane.SliceType.Normal, [0.0, 0.0, 1.0])
        self.assertIs(
            look["owned"]("part"), self.simple.RemoveGhostInformation.return_value
        )
        self.simple.RemoveGhostInformation.assert_called_once_with(Input="part")

    def test_the_colours_and_labels_are_the_same_in_paraview_6_0(self):
        # 6.1 renamed the colour maps and takes other number formats. 6.0.1
        # says nothing about a name or a format that is not its own: it keeps
        # the colours it had, and prints the format on every tick.
        of_a_kind = property(lambda _: types.SimpleNamespace(), lambda *_: None)
        self.simple.Clip = type(
            "Clip", (), {"__init__": lambda *_, **__: None, "ClipType": of_a_kind}
        )
        for old, default, wanted in (
            ("", "{:<#6.3g}", "{:<#.2f}"),
            (" (matplotlib)", "%-#6.3g", "%-#.2f"),
        ):
            maps, bar = {}, mock.MagicMock()
            bar.GetPropertyValue.return_value = default
            self.simple.GetScalarBar.return_value = bar

            class Map(types.SimpleNamespace):
                has = ["Viridis" + old, "Inferno" + old, "Cool to Warm", "Jet"]
                points = "default"

                def ApplyPreset(self, name, rescale):
                    self.range = None
                    self.points = name if name in self.has else self.points

                def GetPropertyValue(self, name):
                    return [self.points] if name == "RGBPoints" else None

                def RescaleTransferFunction(self, low, high):
                    self.range = (low, high)

            self.simple.GetColorTransferFunction.side_effect = (
                lambda name, maps=maps, kind=Map: maps.setdefault(name, kind())
            )
            with self.subTest(names=old or "new"):
                look = self.run_script("gs12_look.py")
                look["LOOKS"]["cutaway"]("surface", "slice")
                self.assertEqual(maps["u"].points, "Viridis" + old)
                self.assertEqual(maps["v"].points, "Inferno" + old)
                self.assertEqual(maps["u"].range, (0.15, 0.5))
                self.assertEqual(maps["v"].range, (0.2, 0.45))
                self.assertEqual(
                    (bar.LabelFormat, bar.RangeLabelFormat), (wanted, wanted)
                )
                maps.clear()
                look["LOOKS"]["same"]("surface")
                self.assertEqual(maps["u"].points, "Cool to Warm")
                self.assertEqual(maps["u"].range, (0.15, 0.5))


class RunLocal(Temp):
    """run_local.sh with a launcher and a verdict that log what they got."""

    locked = False
    tree = "tree"

    def sweep(self, ranks, *more, script="./run_local.sh", **env):
        """The outcome of run_local.sh, or of a site script that calls it, and
        the arguments of every launch and verdict; self.modules has what each
        saw of FROM_MODULES."""
        root = os.path.join(self.dir, self.tree)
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
                    "say = [a[1:], e.get('FROM_MODULES')]\n"
                    "open({0!r}, 'a').write(json.dumps(say) + '\\n')\n"
                    "simulates = '--work' in a and '--posthoc-look' not in a\n"
                    "judges = '--insitu-run' in a\n"
                    "refuses = 'SIM_REFUSES' if simulates else 'LOOK_REFUSES'\n"
                    "if not judges and a[a.index('--ranks') + 1] == "
                    "e.get(refuses):\n"
                    "    sys.exit(78)\n"
                    "if ('--set' in a and 'INSITU_RC' in e and\n"
                    "        a[a.index('--ranks') + 1] == '1'):\n"
                    "    sys.exit(int(e['INSITU_RC']))\n"
                    "sys.exit(int(e.get('SIM_RC' if simulates else\n"
                    "    'JUDGE_RC' if judges else 'NONE', 0)))\n".format(log)
                )
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GS_", "VV_", "SLURM_"))
        }
        clean.update(RANKS=ranks, GS_PYTHON=sys.executable, GS_BIN="/b/gray-scott")
        clean.update(SLURM_SUBMIT_DIR=vignette)
        clean.update(env)
        if self.locked:
            os.makedirs(os.path.join(vignette, "output", ".run_local.lock"))
        proc = subprocess.run(
            ["bash", script] + list(more),
            cwd=vignette,
            env=clean,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=60,
        )
        said = []
        if os.path.exists(log):
            with open(log) as handle:
                said = [json.loads(line) for line in handle]
        self.modules = [modules for _, modules in said]
        return proc, [call for call, _ in said], vignette

    @staticmethod
    def after(call, option):
        for word in call:
            if word.startswith(option + "="):
                return word.partition("=")[2]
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
            # Refused before anything is deleted when there is no pvbatch.
            self.assertEqual(
                ["--needs-pvbatch" in c for c in five], [True] + [False] * 4
            )
            self.assertEqual(
                [verdict[i + 1] for i, w in enumerate(verdict) if w == "--look-status"],
                ["same=0", "cutaway=0"],
            )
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

    def test_a_refused_launch_is_neither_drawn_from_nor_the_reference(self):
        # Its run directories may still hold the last sweep's runs.
        build = os.path.join(self.dir, "build")
        os.makedirs(build)
        for refuses in ("return 1", "exit 1", "exit 0"):
            with self.subTest(refuses=refuses):
                with open(os.path.join(build, "MODULES.sh"), "w") as handle:
                    handle.write(refuses + "\n")
                _, calls, _ = self.sweep(
                    "1 2", GS_BIN_CATALYST=os.path.join(build, "gray-scott")
                )
                self.assertEqual(len(calls), 2)  # the verdicts
                for verdict in calls:
                    self.assertEqual(self.after(verdict, "--sim-status"), "catalyst=78")
                    self.assertEqual(self.after(verdict, "--insitu-status"), "78")
                    self.assertIsNone(self.after(verdict, "--reference-run"))

    def test_a_first_rank_count_that_is_refused_is_not_the_reference(self):
        # The launcher itself refuses: a missing program, say.
        _, calls, vignette = self.sweep("1 2 4", SIM_REFUSES="1")
        verdicts = [c for c in calls if "--insitu-run" in c]
        self.assertEqual(self.after(verdicts[0], "--sim-status"), "catalyst=78")
        self.assertIsNone(self.after(verdicts[1], "--reference-run"))
        self.assertEqual(
            self.after(verdicts[2], "--reference-run"),
            "catalyst=" + os.path.join(vignette, "output", "runs", "catalyst_np2"),
        )

    def test_a_refused_run_keeps_the_picture_to_compare_with_too(self):
        # Its launch would delete the last sweep's, for nothing to compare.
        _, calls, _ = self.sweep("1", SIM_REFUSES="1")
        self.assertEqual(["--insitu-run" in c for c in calls], [False, True])
        self.assertEqual(self.after(calls[1], "--insitu-status"), "78")

    def test_a_blank_list_of_rank_counts_is_refused(self):
        proc, calls, _ = self.sweep(" ")
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("RANKS", proc.stdout)
        self.assertEqual(calls, [])

    def test_the_in_situ_run_has_a_status_of_its_own(self):
        for status, reference in ((3, "catalyst_np1"), (78, None)):
            with self.subTest(status=status):
                _, calls, vignette = self.sweep("1 2", INSITU_RC=str(status))
                one, two = [c for c in calls if "--insitu-run" in c]
                self.assertEqual(self.after(one, "--sim-status"), "catalyst=0")
                self.assertEqual(self.after(one, "--insitu-status"), str(status))
                given = self.after(two, "--reference-run")
                self.assertEqual(given and os.path.basename(given), reference)

    def test_a_rank_count_with_a_refused_look_is_not_the_reference(self):
        _, calls, vignette = self.sweep("1 2 4", LOOK_REFUSES="1")
        verdicts = [c for c in calls if "--insitu-run" in c]
        self.assertIn("cutaway=78", verdicts[0])
        self.assertIsNone(self.after(verdicts[1], "--reference-run"))
        self.assertEqual(
            self.after(verdicts[2], "--reference-run"),
            "catalyst=" + os.path.join(vignette, "output", "runs", "catalyst_np2"),
        )

    def test_a_path_that_json_escapes(self):
        self.tree = 'a "tree" \\ here'
        proc, calls, vignette = self.sweep("1")
        self.assertEqual((proc.returncode, len(calls)), (0, 5), proc.stdout)
        _, _, value = self.after(calls[3], "--set").partition("=")
        self.assertEqual(json.loads(value), os.path.join(vignette, "gs12_insitu.py"))

    def test_a_job_runs_the_build_asked_for_and_stops_when_it_refuses(self):
        build = os.path.join(self.dir, "build")
        os.makedirs(build)
        binary = os.path.join(build, "gray-scott")
        for site in ("ibex", "shaheen"):
            script = os.path.join(VIGNETTE, "gs12_%s_runScript.sbat" % site)
            for modules, expected in (
                # The file names its own install, which is not the one asked for.
                ("export FROM_MODULES=yes GS_BIN=/other/gray-scott", 15),
                ("return 1", 0),
                ("exit 1", 0),
                ("exit 0", 0),
            ):
                with self.subTest(site=site, modules=modules):
                    with open(os.path.join(build, "MODULES.sh"), "w") as handle:
                        handle.write(modules + "\n")
                    proc, calls, _ = self.sweep(
                        "", script=script, GS_BIN_CATALYST=binary
                    )
                    self.assertEqual(proc.returncode, 0 if expected else 1, proc.stdout)
                    self.assertEqual(len(calls), expected)
                    runs = [c for c in calls if "--work" in c]
                    self.assertEqual(self.modules, ["yes"] * expected)
                    self.assertTrue(all("--gs-bin" in c for c in runs))
                    self.assertLessEqual(
                        {self.after(c, "--gs-bin") for c in runs}, {binary}
                    )

    def test_a_failed_verdict_fails_the_sweep(self):
        proc, calls, _ = self.sweep("1 2", JUDGE_RC="1")
        self.assertEqual((proc.returncode, len(calls)), (1, 10))

    def test_extra_arguments_go_to_the_verdict_only(self):
        _, calls, _ = self.sweep("1", "--machine", "shaheen")
        self.assertEqual(calls[4][-2:], ["--machine", "shaheen"])
        self.assertFalse(any("--machine" in call for call in calls[:4]))

    def test_a_catalyst_build_of_its_own_runs_in_its_own_environment(self):
        build = os.path.join(self.dir, "build")
        os.makedirs(build)
        with open(os.path.join(build, "MODULES.sh"), "w") as handle:
            handle.write("export FROM_MODULES=yes GS_BIN=/other/gray-scott\n")
        binary = os.path.join(build, "gray-scott")
        proc, calls, _ = self.sweep("1", GS_BIN_CATALYST=binary)
        self.assertEqual(len(calls), 5, proc.stdout)
        self.assertEqual({self.after(c, "--gs-bin") for c in calls[:4]}, {binary})
        self.assertEqual(self.modules, ["yes"] * 4 + [None])

    def test_two_sweeps_cannot_share_an_output_directory(self):
        self.locked = True
        proc, calls, _ = self.sweep("1")
        self.assertEqual((proc.returncode, calls), (2, []))
        self.assertIn("in use by another run_local.sh", proc.stdout)


if __name__ == "__main__":
    unittest.main()
