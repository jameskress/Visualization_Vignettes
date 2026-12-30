#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_gs09_spot_counting.py -- gs09's verdict, recount and scripts
#
#   python3 -m unittest -v Testing/test_gs09_spot_counting.py
#
# In_Situ_Vignettes/gs09_spotCounting counts the Gray-Scott pattern's spots
# in a running simulation. These tests pin, without a gray-scott build or
# ParaView, that its verdict passes a right count and fails each kind of
# wrong one, that the recount finds spots by its stated definition, and that
# run_local.sh and the site scripts run the build they were asked to run.
#
import csv
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIGNETTE = os.path.join(ROOT, "In_Situ_Vignettes", "gs09_spotCounting")
COMMON = os.path.join(ROOT, "In_Situ_Vignettes", "common", "gs_vignette.py")
COMMIT = "ab" * 20
SPOTS_HEADER = ["step", "spots", "cells", "mean_cells", "largest_cells", "pieces"]


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(VIGNETTE, name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)


class Verdict(Temp):
    """gs09_validate.py on made-up runs: 21 steps, counted every 10,
    recounted every 20."""

    # What the simulation "found": each spot's cells, per step.
    SPOTS = {0: [8], 10: [5, 3], 20: [2] * 150 + [7]}

    def setUp(self):
        super(Verdict, self).setUp()
        self.gs09 = load("gs09_validate")
        # The build check (#182) compares a run's commit with the checkout's:
        # the same made-up one here, wherever these tests run.
        found = mock.patch.object(
            self.gs09.gs_vignette, "checkout_commit", lambda *_: COMMIT
        )
        found.start()
        self.addCleanup(found.stop)

    def simulation(self, name, plotgap):
        run = os.path.join(self.dir, name)
        perf = os.path.join(run, "perf", "r")
        os.makedirs(os.path.join(perf, "steps"))
        meta = {"mpi": {"ranks": 1}, "problem": {"steps": 21, "plotgap": plotgap}}
        meta["git"] = {"commit": COMMIT}
        for path, document in (("metadata", meta), ("summary", {"loop_wall_s": 1.0})):
            with open(os.path.join(perf, path + ".json"), "w") as handle:
                json.dump(document, handle)
        with open(os.path.join(perf, "steps", "node_00000.jsonl"), "w") as handle:
            for step in range(21):
                output = step % plotgap == 0
                record = {
                    "rank": 0,
                    "step": step,
                    "c": {"backend_bytes": 10.0 if output else 0.0},
                    "t": {"compute_step": 0.001, "write_step": 0.01 * output},
                }
                handle.write(json.dumps(record) + "\n")
        return run

    def catalyst(self, name="catalyst", spots=None, rows=None, sizes=None):
        run = self.simulation(name, 10)
        spots = self.SPOTS if spots is None else spots
        if rows is None:
            rows = [self.row(step, sizes) for step, sizes in sorted(spots.items())]
        with open(os.path.join(run, "gs09_spots.csv"), "w", newline="") as handle:
            csv.writer(handle).writerows([SPOTS_HEADER] + rows)
        with open(os.path.join(run, "gs09_sizes.csv"), "w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["step", "cells", "spots"])
            for step, found in sorted((sizes or spots).items()):
                for size in sorted(set(found)):
                    writer.writerow([step, size, found.count(size)])
        return run

    @staticmethod
    def row(step, sizes, pieces=None):
        count, cells = len(sizes), sum(sizes)
        mean = "{0:.3f}".format(cells / count) if count else ""
        pieces = count if pieces is None else pieces
        return [step, count, cells, mean, max(sizes, default=0), pieces]

    def pvti(self, spots=None, status=0, pieces=None, threshold=0.25, plotgap=20):
        run = self.simulation("pvti", plotgap)
        spots = {s: self.SPOTS[s] for s in (0, 20)} if spots is None else spots
        if pieces is None:
            pieces = {step: len(sizes) for step, sizes in spots.items()}
        record = {"threshold": threshold, "sizes": spots, "pieces": pieces}
        with open(os.path.join(run, "gs09_recount.json"), "w") as handle:
            json.dump(record, handle)
        with open(os.path.join(run, "posthoc_launch.json"), "w") as handle:
            json.dump({"status": status, "wall_s": 1.0}, handle)
        return run

    def judge(self, catalyst, pvti, reference=None, launched=0):
        """(exit status, {assertion: passed}, results) of the real verdict."""
        out = tempfile.mkdtemp(dir=self.dir)
        argv = ["--ranks", "1", "--no-metrics", "--output-dir", out]
        argv += ["--testing-dir", out]
        for variant, run in (("catalyst", catalyst), ("pvti", pvti)):
            if run:
                argv += ["--run", variant + "=" + run]
                argv += ["--sim-status", "{0}={1}".format(variant, launched)]
        if reference:
            argv += ["--reference-run", "catalyst=" + reference]
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            status = self.gs09.main(argv)
        with open(os.path.join(out, "gs09_spotCounting_results.json")) as handle:
            results = json.load(handle)
        passed = {a["name"]: a["passed"] for a in results["assertions"]}
        return status, passed, results

    def assertFailsOnly(self, judged, *words):
        """The verdict failed, and exactly one check did: the one named."""
        status, passed, _ = judged
        self.assertNotEqual(status, 0)
        failed = [name for name, ok in passed.items() if not ok]
        self.assertEqual(len(failed), 1, failed)
        for word in words:
            self.assertIn(word, failed[0])

    def test_a_right_count_passes(self):
        reference = self.catalyst("reference")
        status, passed, results = self.judge(self.catalyst(), self.pvti(), reference)
        self.assertEqual(status, 0, passed)
        metrics = results["metrics"]
        self.assertEqual(metrics["final_spots"], 151)
        self.assertEqual(metrics["final_cells"], 307)
        self.assertEqual(metrics["final_largest_cells"], 7)

    def test_a_missing_row_fails(self):
        rows = [self.row(s, self.SPOTS[s]) for s in (0, 20)]
        spots = {s: self.SPOTS[s] for s in (0, 20)}
        judged = self.judge(self.catalyst(spots=spots, rows=rows), self.pvti())
        self.assertFailsOnly(judged, "one row for each output step")

    def test_a_repeated_row_fails(self):
        rows = [self.row(s, self.SPOTS[s]) for s in (0, 10, 10, 20)]
        judged = self.judge(self.catalyst(rows=rows), self.pvti())
        self.assertFailsOnly(judged, "one row for each output step")

    def test_each_column_must_match_the_sizes(self):
        good = [self.row(s, self.SPOTS[s]) for s in (0, 10, 20)]
        # spots, cells, mean_cells, largest_cells
        for column, value in ((1, 3), (2, 9), (3, "4.001"), (4, 6)):
            with self.subTest(column=SPOTS_HEADER[column]):
                rows = [list(row) for row in good]
                rows[1][column] = value
                rows[1][5] = 3
                name = "c{0}".format(column)
                pvti = self.pvti()
                judged = self.judge(self.catalyst(name, rows=rows), pvti)
                shutil.rmtree(pvti)
                self.assertFailsOnly(judged, "match its spot sizes")

    def test_fewer_pieces_than_spots_fails(self):
        rows = [self.row(s, self.SPOTS[s]) for s in (0, 10, 20)]
        rows[1][5] = 1
        judged = self.judge(self.catalyst(rows=rows), self.pvti())
        self.assertFailsOnly(judged, "match its spot sizes")

    def test_sizes_for_a_step_without_a_row_fail(self):
        # Step 5 is no output step: its sizes belong to nothing.
        sizes = dict(self.SPOTS)
        sizes[5] = [1]
        judged = self.judge(self.catalyst(sizes=sizes), self.pvti())
        self.assertFailsOnly(judged, "match its spot sizes")

    def test_the_per_rank_counts_must_agree_too(self):
        # The wrong answer the vignette shows has to be the right wrong one:
        # what each rank counts alone, not how many ranks each spot is on.
        judged = self.judge(self.catalyst(), self.pvti(pieces={0: 1, 20: 160}))
        self.assertFailsOnly(judged, "the same per-rank counts")
        self.assertIn("the same per-rank counts", str(judged[2]["assertions"]))

    def test_a_recount_at_another_threshold_fails(self):
        judged = self.judge(self.catalyst(), self.pvti(threshold=0.3))
        self.assertFailsOnly(judged, "the same threshold")
        self.assertIn("recount 0.3, in situ 0.25", str(judged[2]["assertions"]))

    def test_runs_with_no_step_in_common_fail(self):
        # Nothing was compared: that must not pass as agreement.
        judge_run = self.gs09.gs_vignette.judge_run

        def shifted(ctx, args, variant):
            facts = judge_run(ctx, args, variant)
            return dict(facts, expected=[1, 12]) if variant == "pvti" else facts

        run = self.pvti({1: [8], 12: [5, 3]})
        with mock.patch.object(self.gs09.gs_vignette, "judge_run", shifted):
            _, passed, _ = self.judge(self.catalyst(), run)
        failed = [name for name, ok in passed.items() if not ok]
        self.assertEqual(len(failed), 2, failed)
        for name in failed:
            self.assertIn("in situ and recounted from files", name)

    def test_a_recount_that_left_no_file_fails(self):
        run = self.pvti()
        os.remove(os.path.join(run, "gs09_recount.json"))
        self.assertFailsOnly(self.judge(self.catalyst(), run), "the recount ran")

    def test_the_bytes_saved_are_the_files_and_the_blocks(self):
        run = self.pvti()
        os.makedirs(os.path.join(run, "gs-0000"))
        for name, size in (("gs-0000.pvti", 10), ("gs-0000/0.vti", 300)):
            with open(os.path.join(run, name), "w") as handle:
                handle.write("x" * size)
        self.assertEqual(self.gs09.saved_bytes(run), 310)

    def test_a_step_with_no_spot_is_allowed(self):
        spots = dict(self.SPOTS)
        spots[10] = []
        status, passed, _ = self.judge(self.catalyst(spots=spots), self.pvti())
        self.assertEqual(status, 0, passed)

    def test_the_recount_must_agree(self):
        # The same number of spots and cells, one cell moved between two spots.
        sizes = [2] * 148 + [1, 3, 7]
        judged = self.judge(self.catalyst(), self.pvti({0: [8], 20: sizes}))
        self.assertFailsOnly(judged, "recounted from files")
        self.assertIn(
            "step 20: 151 spots of 307 cells in both, but the number with 1 "
            "cell(s) is 0, not 1",
            str(judged[2]["assertions"]),
        )

    def test_a_refused_launch_is_not_judged_by_what_is_there(self):
        # 78: the run directories hold an earlier sweep's good runs.
        status, passed, _ = self.judge(self.catalyst(), self.pvti(), launched=78)
        self.assertNotEqual(status, 0)
        self.assertNotIn("in situ and recounted", str(passed))

    def test_a_build_of_other_source_fails(self):
        catalyst = self.catalyst()
        path = os.path.join(catalyst, "perf", "r", "metadata.json")
        with open(path) as handle:
            meta = json.load(handle)
        meta["git"]["commit"] = "cd" * 20
        with open(path, "w") as handle:
            json.dump(meta, handle)
        judged = self.judge(catalyst, self.pvti())
        self.assertFailsOnly(judged, "catalyst: the build matches the checkout")

    def test_a_recount_with_a_missing_step_fails(self):
        judged = self.judge(self.catalyst(), self.pvti({0: [8]}))
        failed = [name for name, ok in judged[1].items() if not ok]
        self.assertIn("pvti: every saved step was recounted", failed)

    def test_a_recount_that_failed_or_never_ran_fails(self):
        catalyst = self.catalyst()
        failed_run = self.pvti(status=1)
        self.assertFailsOnly(self.judge(catalyst, failed_run), "the recount ran")
        os.remove(os.path.join(failed_run, "posthoc_launch.json"))
        self.assertFailsOnly(self.judge(catalyst, failed_run), "the recount ran")

    def test_another_rank_count_must_find_the_same_spots(self):
        spots = dict(self.SPOTS)
        spots[10] = [4, 4]
        reference = self.catalyst("reference", spots=spots)
        judged = self.judge(self.catalyst(), self.pvti(), reference)
        self.assertFailsOnly(judged, "as on the other rank count")

    def test_a_reference_with_other_steps_fails(self):
        # The steps they share agree; the reference has one more, or less.
        more = dict(self.SPOTS)
        more[30] = []
        less = {s: self.SPOTS[s] for s in (0, 10)}
        for name, spots in (("more", more), ("less", less)):
            with self.subTest(reference=name):
                pvti = self.pvti()
                judged = self.judge(
                    self.catalyst("run-" + name), pvti, self.catalyst(name, spots=spots)
                )
                shutil.rmtree(pvti)
                self.assertFailsOnly(judged, "as on the other rank count")

    def test_a_reference_without_tables_fails(self):
        judged = self.judge(self.catalyst(), self.pvti(), self.dir)
        self.assertFailsOnly(judged, "as on the other rank count")

    def test_a_pattern_that_never_formed_fails(self):
        spots = {0: [8], 10: [8], 20: [8]}
        judged = self.judge(self.catalyst(spots=spots), self.pvti({0: [8], 20: [8]}))
        self.assertFailsOnly(judged, "split into many spots")

    def test_no_table_still_judges_the_recount(self):
        catalyst = self.catalyst()
        os.remove(os.path.join(catalyst, "gs09_spots.csv"))
        judged = self.judge(catalyst, self.pvti())
        self.assertFailsOnly(judged, "the spots were counted")
        self.assertIn("pvti: every saved step was recounted", judged[1])

    def test_one_run_alone_is_refused(self):
        status, _, results = self.judge(self.catalyst(), None)
        self.assertNotEqual(status, 0)
        self.assertIn("run together", results["message"])


@unittest.skipIf(np is None, "needs numpy")
class Recount(unittest.TestCase):
    """The recount's own definition of a spot, on small grids."""

    def setUp(self):
        names = ("paraview", "paraview.vtk", "vtkmodules", "vtkmodules.util")
        names += ("vtkmodules.util.numpy_support", "vtkmodules.vtkIOXML")
        stubs = {name: types.ModuleType(name) for name in names}
        stubs["paraview.vtk"].vtkMultiProcessController = None
        stubs["vtkmodules.util.numpy_support"].vtk_to_numpy = None
        for reader in ("vtkXMLImageDataReader", "vtkXMLPImageDataReader"):
            setattr(stubs["vtkmodules.vtkIOXML"], reader, None)
        with mock.patch.dict(sys.modules, stubs):
            self.recount = load("gs09_posthoc")

    def test_all_eight_corners_count(self):
        v = np.zeros((3, 3, 3))
        v[:2, :2, :2] = 0.25  # exactly at the threshold: inside
        cells = self.recount.cells_inside(v, 0.25)
        self.assertEqual(cells.shape, (2, 2, 2))
        self.assertEqual(np.argwhere(cells).tolist(), [[0, 0, 0]])
        v[1, 1, 1] = 0.2499
        self.assertFalse(self.recount.cells_inside(v, 0.25).any())

    def test_cells_that_share_a_corner_are_one_spot(self):
        cells = np.zeros((4, 4, 4), bool)
        cells[0, 0, 0] = cells[1, 1, 1] = True  # one corner in common
        cells[3, 3, 3] = True  # a cell away from the others
        self.assertEqual(self.recount.spot_sizes(cells), [2, 1])
        # Neighbours on every side, not only the higher one: whichever cell
        # the count starts from, the five are one spot.
        cells = np.zeros((3, 3, 3), bool)
        for cell in ((1, 1, 1), (0, 0, 0), (2, 2, 2), (0, 2, 0), (2, 0, 2)):
            cells[cell] = True
        self.assertEqual(self.recount.spot_sizes(cells), [5])

    def test_opposite_sides_of_the_grid_are_not_joined(self):
        cells = np.zeros((4, 4, 4), bool)
        cells[0, 0, 0] = cells[3, 0, 0] = True
        self.assertEqual(self.recount.spot_sizes(cells), [1, 1])

    def test_no_spot(self):
        self.assertEqual(self.recount.spot_sizes(np.zeros((2, 2, 2), bool)), [])

    def test_the_per_rank_counts_are_added_up(self):
        run = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, run)
        block, whole = np.zeros((2, 2, 2)), np.zeros((2, 2, 3))
        block[:], whole[:] = 1, 1  # one spot of two cells, a cell on each rank
        grids = {os.path.join(run, "gs-7.pvti"): whole}
        os.makedirs(os.path.join(run, "gs-7"))
        for rank in "01":
            grids[os.path.join(run, "gs-7", "gs-7_" + rank + ".vti")] = block
        for path in grids:
            open(path, "w").close()
        self.recount.read_v = grids.__getitem__
        with mock.patch.object(sys, "argv", ["x", "--run-dir", run]):
            with mock.patch("builtins.print"):
                self.recount.main()
        with open(os.path.join(run, "gs09_recount.json")) as handle:
            found = json.load(handle)
        self.assertEqual(
            found, {"threshold": 0.25, "sizes": {"7": [2]}, "pieces": {"7": 2}}
        )


class CatalystScript(unittest.TestCase):
    """What the script asks ParaView for. The filters themselves run only
    with ParaView: the verdict's recount checks them, on every site."""

    def setUp(self):
        with open(os.path.join(VIGNETTE, "gs09_catalyst.py")) as handle:
            self.source = handle.read()

    def test_the_threshold_is_the_same_everywhere(self):
        for name in ("gs09_catalyst.py", "gs09_posthoc.py", "gs09_validate.py"):
            with self.subTest(name=name):
                with open(os.path.join(VIGNETTE, name)) as handle:
                    found = re.findall(r"(?m)^THRESHOLD = (\S+)", handle.read())
                self.assertEqual(found, ["0.25"])
        with open(os.path.join(VIGNETTE, "README.md")) as handle:
            self.assertIn("V concentration of 0.25 or more", handle.read())

    def script(self):
        """The script as a module, its ParaView replaced by stand-ins."""
        names = ("paraview", "paraview.simple", "paraview.vtk", "vtkmodules")
        names += ("vtkmodules.util", "vtkmodules.util.numpy_support")
        stubs = {name: mock.MagicMock() for name in names}
        stubs["vtkmodules.util.numpy_support"].vtk_to_numpy = lambda array: array
        with mock.patch.dict(sys.modules, stubs):
            return load("gs09_catalyst")

    @staticmethod
    def mesh(cells, points):
        """A stand-in for a rank's mesh: the corner points of each cell."""
        mesh = mock.MagicMock()
        mesh.GetCells().GetConnectivityArray.return_value = np.ravel(cells)
        mesh.GetNumberOfPoints.return_value = points
        return mesh

    # Four cells in a chain that share a corner each, listed out of order, a
    # cell apart, and two points that no cell uses.
    CHAIN = [
        list(range(21, 29)),
        list(range(0, 8)),
        list(range(14, 22)),
        list(range(7, 15)),
        list(range(30, 38)),
    ]

    @unittest.skipIf(np is None, "needs NumPy")
    def test_a_rank_counts_the_groups_of_its_own_cells(self):
        count = self.script().count_alone
        self.assertEqual(count(self.mesh(self.CHAIN, 39)), 2)
        self.assertEqual(count(self.mesh(self.CHAIN[:1], 39)), 1)
        self.assertEqual(count(self.mesh([self.CHAIN[0], self.CHAIN[3]], 39)), 2)

    @unittest.skipIf(np is None, "needs NumPy")
    def test_a_row_has_the_spots_and_the_per_rank_count(self):
        # Two spots over all ranks; this rank's part of the first is two
        # groups of its own, joined only on another rank.
        script, rows = self.script(), {}
        script.over_ranks = lambda values, operation: np.array(values)
        script.write_rows = lambda path, mode, new: rows.update({path: new})
        mesh = self.mesh([self.CHAIN[0], self.CHAIN[1], self.CHAIN[4]], 39)
        script.my_cells = lambda data: [mesh]
        script.region_ids = lambda meshes: np.array([0, 0, 1])
        script.catalyst_execute(types.SimpleNamespace(time=0.0, timestep=100))
        self.assertEqual(rows["gs09_spots.csv"], [[100, 2, 3, "1.500", 2, 3]])
        self.assertEqual(rows["gs09_sizes.csv"], [[100, 1, 1], [100, 2, 1]])

    def test_the_filters_in_their_order(self):
        lines = [line.split("  #")[0].strip() for line in self.source.split("\n")]
        at = -1
        for line in (
            'inside = Threshold(registrationName="inside", Input=producer)',
            'inside.Scalars = ["POINTS", "v"]',
            'inside.ThresholdMethod = "Above Upper Threshold"',
            "inside.UpperThreshold = THRESHOLD",
            "inside.AllScalars = 1",
            'owned = RemoveGhostInformation(registrationName="owned", Input=inside)',
            'spots = Connectivity(registrationName="spots", Input=owned)',
            'spots.ExtractionMode = "Extract All Regions"',
            "spots.ColorRegions = 1",
            "spots.UpdatePipeline(info.time)",
        ):
            self.assertIn(line, lines)
            self.assertGreater(lines.index(line), at, line)
            at = lines.index(line)


class SameRun(unittest.TestCase):
    def test_both_settings_are_the_same_simulation(self):
        settings = []
        for variant in ("catalyst", "pvti"):
            with open(os.path.join(VIGNETTE, "gs09_" + variant + ".json")) as handle:
                settings.append(json.load(handle))
        for document in settings:
            for key in ("plotgap", "output_type", "output_file_name"):
                document.pop(key)
        self.assertEqual(*settings)


class Scripts(Temp):
    """run_local.sh and the site scripts, with a launcher and a verdict that
    only log what they were given. The build to run is chosen as gs01 and
    gs03 choose it, and runs in its own environment."""

    EXPORTS = "export GS_BIN=/another/gray-scott GS_BIN_CATALYST=/another/gray-scott\n"

    def setUp(self):
        super(Scripts, self).setUp()
        self.log = os.path.join(self.dir, "log")
        self.other = self.build("other")
        self.catalyst = self.build("catalyst")
        self.without = self.paraview(
            "without", "ModuleNotFoundError: No module named 'numpy'"
        )

    def paraview(self, name, says):
        """The lib/catalyst of a ParaView whose pvpython prints this, and
        fails."""
        for part in ("bin", os.path.join("lib", "catalyst")):
            os.makedirs(os.path.join(self.dir, name, part))
        path = os.path.join(self.dir, name, "bin", "pvpython")
        with open(path, "w") as handle:
            handle.write('#!/bin/sh\necho "{0}" >&2\nexit 1\n'.format(says))
        os.chmod(path, 0o755)
        return os.path.join(self.dir, name, "lib", "catalyst")

    def build(self, name):
        """A build whose MODULES.sh names another binary, as a site's can."""
        build = os.path.join(self.dir, name)
        os.makedirs(build)
        open(os.path.join(build, "gray-scott"), "w").close()
        with open(os.path.join(build, "MODULES.sh"), "w") as handle:
            handle.write("ignored=$NOT_SET\n" + self.EXPORTS)
            handle.write("export LOADED=${{LOADED:-}}{0},\n".format(name))
        return os.path.join(build, "gray-scott")

    def run_script(self, script=None, **env):
        """(result, launches and verdicts) of run_local.sh, or of a site
        script calling it, in a tree of its own."""
        root = tempfile.mkdtemp(dir=self.dir)
        vignette = os.path.join(root, "gs09_spotCounting")
        os.makedirs(os.path.join(root, "common"))
        os.makedirs(vignette)
        shutil.copy(os.path.join(VIGNETTE, "run_local.sh"), vignette)
        for path, name in (
            (os.path.join(root, "common", "gs_vignette.py"), "SIM"),
            (os.path.join(vignette, "gs09_validate.py"), "VERDICT"),
        ):
            with open(path, "w") as handle:
                handle.write(
                    "import importlib.util, json, os, sys\n"
                    "e, a = os.environ, sys.argv\n"
                    "if __name__ == '__main__':\n"
                    "    given = a[a.index('--gs-bin') + 1] if '--gs-bin' in a else ''\n"
                    "    with open({0!r}, 'a') as f:\n"
                    "        f.write(json.dumps([{1!r}, e.get('LOADED', ''), "
                    "given or e.get('GS_BIN'), a[1:]]) + '\\n')\n"
                    "    if a[a.index('--ranks') + 1] == e.get('{1}_REFUSES'):\n"
                    "        sys.exit(78)\n"
                    "    sys.exit(int(e.get('{1}_RC', 0)))\n"
                    # Imported, to ask where ParaView is: the real answer.
                    "spec = importlib.util.spec_from_file_location('real', {2!r})\n"
                    "real = importlib.util.module_from_spec(spec)\n"
                    "spec.loader.exec_module(real)\n"
                    "catalyst_library_dir = real.catalyst_library_dir\n".format(
                        self.log, name, COMMON
                    )
                )
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GS_", "VV_", "SLURM_"))
            and k not in ("LOADED", "RANKS", "CATALYST_LIB")
        }
        clean.update(env, GS_PYTHON=sys.executable, SLURM_SUBMIT_DIR=vignette)
        if os.path.exists(self.log):
            os.remove(self.log)
        proc = subprocess.run(
            ["bash", os.path.join(VIGNETTE, script) if script else "./run_local.sh"],
            cwd=vignette,
            env=clean,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=60,
        )
        calls = []
        if os.path.exists(self.log):
            with open(self.log) as handle:
                calls = [json.loads(line) for line in handle]
        return proc, calls

    def test_site_scripts_run_the_build_asked_for_in_its_environment(self):
        for site in ("ibex", "shaheen"):
            for env, name, binary in (
                (dict(GS_BIN=self.other), "other,", self.other),
                (
                    dict(GS_BIN=self.other, GS_BIN_CATALYST=self.catalyst),
                    "catalyst,",
                    self.catalyst,
                ),
            ):
                with self.subTest(site=site, env=sorted(env)):
                    script = "gs09_{0}_runScript.sbat".format(site)
                    proc, calls = self.run_script(script, **env)
                    self.assertEqual(proc.returncode, 0, proc.stdout)
                    sims = [c for c in calls if c[0] == "SIM"]
                    self.assertEqual(len(sims), 6)  # 3 rank counts, 2 variants
                    self.assertEqual({(c[1], c[2]) for c in sims}, {(name, binary)})

    def test_site_scripts_take_the_modules_named_for_the_catalyst_build(self):
        # GS_MODULES belongs to GS_BIN, which may be the Ascent build.
        named = os.path.join(self.dir, "named.sh")
        with open(named, "w") as handle:
            handle.write("export LOADED=${LOADED:-}named,\n")
        both = dict(GS_BIN=self.other, GS_BIN_CATALYST=self.catalyst)
        for site in ("ibex", "shaheen"):
            for env, loaded in (
                (dict(both, GS_MODULES_CATALYST=named), "named,"),
                (dict(both, GS_MODULES=named), "catalyst,"),
                (dict(GS_BIN=self.other, GS_MODULES=named), "named,"),
            ):
                with self.subTest(site=site, env=sorted(env)):
                    script = "gs09_{0}_runScript.sbat".format(site)
                    proc, calls = self.run_script(script, **env)
                    self.assertEqual(proc.returncode, 0, proc.stdout)
                    self.assertEqual({c[1] for c in calls if c[0] == "SIM"}, {loaded})

    def test_a_job_exits_with_the_verdicts_status(self):
        for site in ("ibex", "shaheen"):
            with self.subTest(site=site):
                proc, calls = self.run_script(
                    "gs09_{0}_runScript.sbat".format(site),
                    GS_BIN=self.other,
                    VERDICT_RC="1",
                )
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertTrue(calls)

    def test_a_job_stops_when_its_modules_refuse(self):
        # Going on would replace the last runs, in the wrong environment.
        for site in ("ibex", "shaheen"):
            for end in ("return 1", "exit 1", "exit 0"):
                with self.subTest(site=site, end=end):
                    with open(os.path.join(self.dir, "other", "MODULES.sh"), "w") as f:
                        f.write(end + "\n")
                    script = "gs09_{0}_runScript.sbat".format(site)
                    proc, calls = self.run_script(script, GS_BIN=self.other)
                    self.assertEqual(proc.returncode, 1, proc.stdout)
                    self.assertEqual(calls, [])

    def test_run_local_keeps_the_binary_a_modules_file_would_replace(self):
        for env in ({}, {"GS_BIN": self.other}):  # GS_BIN_CATALYST wins
            with self.subTest(env=env):
                proc, calls = self.run_script(
                    RANKS="1", GS_BIN_CATALYST=self.catalyst, **env
                )
                self.assertEqual(proc.returncode, 0, proc.stdout)
                sims = [(c[1], c[2]) for c in calls if c[0] == "SIM"]
                self.assertEqual(sims, [("catalyst,", self.catalyst)] * 2)

    def test_run_local_refuses_modules_that_do_not_exist(self):
        proc, calls = self.run_script(
            RANKS="1", GS_BIN=self.other, GS_MODULES_CATALYST="/none/MODULES.sh"
        )
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("/none/MODULES.sh", proc.stdout)
        self.assertEqual(calls, [])

    def test_a_paraview_without_numpy_stops_the_sweep(self):
        env = dict(RANKS="1", GS_BIN=self.other, CATALYST_LIB=self.without)
        proc, calls = self.run_script(**env)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertRegex(proc.stdout, "ERROR: .*/without/.*has no NumPy")
        self.assertEqual(calls, [])
        # The one that the build's own MODULES.sh sets counts, here and in a job,
        # also when it points PYTHONPATH at another Python's library, as a
        # ParaView module can, or sets variables this script uses too, or its
        # own arguments (#311).
        library = os.path.join(self.dir, "library")
        os.makedirs(library)
        with open(os.path.join(library, "json.py"), "w") as handle:
            handle.write('raise AssertionError("SRE module mismatch")\n')
        with open(os.path.join(self.dir, "catalyst", "MODULES.sh"), "a") as handle:
            # declare: a local variable, if the file were loaded in a function.
            handle.write("declare -x CATALYST_LIB={0}\n".format(self.without))
            handle.write("export PYTHONPATH={0}\n".format(library))
            handle.write("export PYTHON=/none COMMON=/none MODS=/none\n")
            handle.write("set -- /none /none; set -e\n")
        for script in (None, "gs09_ibex_runScript.sbat", "gs09_shaheen_runScript.sbat"):
            with self.subTest(script=script):
                proc, calls = self.run_script(
                    script, RANKS="1", GS_BIN_CATALYST=self.catalyst
                )
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertIn("has no NumPy", proc.stdout)
                self.assertEqual(calls, [])

    def test_the_paraview_a_build_tree_names_is_asked(self):
        # No CATALYST_LIB: the launcher reads the CMakeCache.txt beside the
        # binary, so the check does too.
        cmake = os.path.join(os.path.dirname(self.without), "cmake", "catalyst-2.0")
        os.makedirs(cmake)
        for name in ("other", "catalyst"):
            with open(os.path.join(self.dir, name, "CMakeCache.txt"), "w") as handle:
                handle.write("catalyst_DIR:PATH={0}\n".format(cmake))
        named = os.path.join(self.dir, "named.sh")
        with open(named, "w") as handle:
            handle.write("export GS_BIN={0}\n".format(self.other))
        for env in (
            dict(GS_BIN=self.other),
            dict(GS_BIN="~/other/gray-scott", HOME=self.dir),
            dict(GS_BIN_CATALYST=self.catalyst),
            dict(GS_MODULES_CATALYST=named),  # the file's own GS_BIN
        ):
            with self.subTest(env=sorted(env)):
                proc, calls = self.run_script(RANKS="1", **env)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertIn("has no NumPy", proc.stdout)
                self.assertEqual(calls, [])

    def test_only_the_runs_own_paraview_can_stop_the_sweep(self):
        # Another ParaView, first on PATH or named for the recount, says
        # nothing about the one that runs the script; nor does a pvpython
        # that fails in another way, or one that cannot be found.
        other = os.path.join(os.path.dirname(self.without), "..", "bin")
        path = other + os.pathsep + os.environ["PATH"]
        for lib in (self.paraview("with", ""), self.paraview("odd", "no display"), ""):
            with self.subTest(lib=lib):
                proc, calls = self.run_script(
                    RANKS="1",
                    GS_BIN=self.other,
                    PATH=path,
                    GS_PVBATCH=os.path.join(other, "pvbatch"),
                    CATALYST_LIB=lib,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout)
                self.assertEqual(len(calls), 3)

    def test_a_modules_file_that_refuses_is_not_a_paraview_without_numpy(self):
        with open(os.path.join(self.dir, "catalyst", "MODULES.sh"), "w") as handle:
            handle.write("echo the wrong ParaView; return 1\n")
        proc, calls = self.run_script(
            RANKS="1", GS_BIN_CATALYST=self.catalyst, CATALYST_LIB=self.without
        )
        self.assertNotIn("NumPy", proc.stdout)
        self.assertIn("the wrong ParaView", proc.stdout)
        self.assertEqual([c[0] for c in calls], ["VERDICT"])

    def test_modules_that_fail_are_a_refused_launch(self):
        # The run directories still hold the last runs, which the verdict must
        # not take for this one's.
        for wrong in ("return 1", "exit 1", "exit 0"):
            with self.subTest(wrong=wrong):
                with open(os.path.join(self.dir, "catalyst", "MODULES.sh"), "w") as f:
                    f.write(wrong + "\n")
                _, calls = self.run_script(RANKS="1", GS_BIN_CATALYST=self.catalyst)
                ((name, _, _, argv),) = calls
                self.assertEqual(name, "VERDICT")
                self.assertIn("catalyst=78", argv)
                self.assertIn("pvti=78", argv)

    def test_a_refused_rank_count_is_no_reference_for_the_others(self):
        _, calls = self.run_script(RANKS="1 2 4", GS_BIN=self.other, SIM_REFUSES="1")
        verdicts = [c[3] for c in calls if c[0] == "VERDICT"]
        self.assertIn("catalyst=78", verdicts[0])
        self.assertNotIn("--reference-run", verdicts[1])
        reference = verdicts[2][verdicts[2].index("--reference-run") + 1]
        self.assertTrue(reference.endswith("catalyst_np2"), reference)

    def test_one_sweep_at_a_time_uses_an_output_directory(self):
        out = os.path.join(self.dir, "out")
        lock = os.path.join(out, ".run_local.lock")
        os.makedirs(lock)
        with open(os.path.join(lock, "owner"), "w") as handle:
            handle.write("another-host 12345 somebody\n")
        env = dict(RANKS="1", GS_BIN=self.other, GS_OUTPUT=out)
        proc, calls = self.run_script(**env)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertEqual(calls, [])
        self.assertTrue(os.path.isdir(lock))
        # And a sweep that has ended leaves the directory free.
        shutil.rmtree(lock)
        proc, _ = self.run_script(**env)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(os.path.exists(lock))

    def test_run_local_gives_the_verdict_each_run_and_status(self):
        proc, calls = self.run_script(RANKS="1 2 4", GS_BIN=self.other, SIM_RC="7")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        verdicts = [c[3] for c in calls if c[0] == "VERDICT"]
        self.assertEqual(len(verdicts), 3)
        for argv in verdicts:
            self.assertIn("catalyst=7", argv)
            self.assertIn("pvti=7", argv)
        self.assertNotIn("--reference-run", verdicts[0])
        for argv in verdicts[1:]:  # each against the first, not the last
            reference = argv[argv.index("--reference-run") + 1]
            self.assertTrue(reference.startswith("catalyst="), reference)
            self.assertTrue(reference.endswith("catalyst_np1"), reference)

    def test_run_local_fails_when_a_verdict_does(self):
        proc, _ = self.run_script(RANKS="1", GS_BIN=self.other, VERDICT_RC="1")
        self.assertEqual(proc.returncode, 1, proc.stdout)


class Workflow(unittest.TestCase):
    def test_an_edit_of_any_gs_file_runs_these_tests(self):
        # The filter named the verdicts and run_local.sh only: a change to the
        # recount or a site script alone started none of the tests above.
        path = os.path.join(ROOT, ".github", "workflows", "harness-tests.yml")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        # For a push to master and for a pull request.
        self.assertEqual(text.count("- 'In_Situ_Vignettes/gs*/**'\n"), 2)


if __name__ == "__main__":
    unittest.main()
