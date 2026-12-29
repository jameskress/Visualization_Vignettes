#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_gs_vignette.py -- the shared half of the Gray-Scott in situ vignettes
#
#   python3 -m unittest -v Testing/test_gs_vignette.py
#
# In_Situ_Vignettes/common/gs_vignette.py launches the miniapp and reads its
# performance log for every gsNN vignette (#170). These tests pin what the
# verdicts depend on, without a gray-scott build: settings templates are
# never silently extended, the per-step numbers come from the slowest rank,
# the first output step is kept apart, a short or reused log is refused, the
# Catalyst library comes from the build's own CMakeCache, and a missing
# baseline is a note while a differing one fails.
#
# Needs Pillow for the image tests, as the harness does.
#
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "In_Situ_Vignettes", "common"))
import gs_vignette  # noqa: E402

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def step(rank, number, compute, write=0.0, backend_bytes=0.0):
    return {
        "rank": rank,
        "step": number,
        "rss_MB": 100.0 + rank,
        "c": {"backend_bytes": backend_bytes},
        "t": {"compute_step": compute, "write_step": write},
    }


class clean_env(object):
    """Unset some environment variables for a block, then restore them."""

    def __init__(self, *names):
        self.names = names

    def __enter__(self):
        self.saved = {n: os.environ.pop(n, None) for n in self.names}

    def __exit__(self, *exc):
        for name, value in self.saved.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write_log(self, records, name="node_00000.jsonl"):
        os.makedirs(os.path.join(self.dir, "steps"), exist_ok=True)
        with open(os.path.join(self.dir, "steps", name), "a") as handle:
            for record in records:
                handle.write(json.dumps(record) + "\n")


class StepSummary(Temp):
    def test_slowest_rank_first_output_apart(self):
        # Two ranks, four steps, output on steps 0 and 2.
        self.write_log(
            [
                step(0, 0, 0.001, 5.0, 10),
                step(1, 0, 0.003, 4.0, 10),
                step(0, 1, 0.001),
                step(1, 1, 0.002),
                step(0, 2, 0.001, 0.2, 10),
                step(1, 2, 0.001, 0.3, 10),
                step(0, 3, 0.004),
                step(1, 3, 0.001),
            ]
        )
        stats = gs_vignette.step_summary(self.dir, ranks=2)
        self.assertEqual(stats["output_steps"], [0, 2])
        self.assertAlmostEqual(
            stats["sim_s_per_step"], (0.003 + 0.002 + 0.001 + 0.004) / 4
        )
        self.assertAlmostEqual(stats["vis_first_s"], 5.0)
        self.assertAlmostEqual(stats["vis_s_per_step"], 0.3)
        # Each step's slowest rank, summed (5.0 + 0.3), not the slowest
        # rank's own sum (rank 0: 5.0 + 0.2).
        self.assertAlmostEqual(stats["vis_total_s"], 5.3)
        self.assertEqual(stats["steps"], 4)

    def test_records_split_across_node_files(self):
        self.write_log([step(0, 0, 0.001, 1.0, 10)], "node_00000.jsonl")
        self.write_log([step(1, 0, 0.002, 2.0, 10)], "node_00001.jsonl")
        stats = gs_vignette.step_summary(self.dir, ranks=2)
        self.assertAlmostEqual(stats["vis_first_s"], 2.0)

    def test_missing_rank_is_refused(self):
        self.write_log([step(0, 0, 0.001), step(1, 0, 0.001), step(0, 1, 0.001)])
        with self.assertRaisesRegex(RuntimeError, "fewer than 2 ranks"):
            gs_vignette.step_summary(self.dir, ranks=2)

    def test_no_timers_is_explained(self):
        with self.assertRaisesRegex(RuntimeError, "ENABLE_TIMERS"):
            gs_vignette.step_summary(self.dir, ranks=1)


class OutputSteps(Temp):
    def test_plain_burn_in_and_restart(self):
        plain = {"steps": 1000, "plotgap": 100}
        self.assertEqual(
            gs_vignette.expected_output_steps(plain), list(range(0, 1000, 100))
        )
        burn = dict(plain, burn_in_steps=250)
        self.assertEqual(gs_vignette.expected_output_steps(burn)[0], 300)
        restart = dict(plain, restart_step=500)
        self.assertEqual(
            gs_vignette.expected_output_steps(restart), [500, 600, 700, 800, 900]
        )

    def test_one_output_step_has_no_average(self):
        self.write_log([step(0, 0, 0.001, 2.0, 10), step(0, 1, 0.001)])
        stats = gs_vignette.step_summary(self.dir, ranks=1)
        self.assertEqual(stats["vis_first_s"], 2.0)
        self.assertIsNone(stats["vis_s_per_step"])


class Launch(Temp):
    def args(self, work, **extra):
        values = dict(
            vignette_dir=self.vignette,
            variant="ascent",
            ranks=1,
            work=work,
            launcher="true {ranks}",
            gs_bin=self.binary,
            catalyst_lib=None,
            pvbatch=None,
            set=None,
        )
        values.update(extra)
        return types.SimpleNamespace(**values)

    def setUp(self):
        super(Launch, self).setUp()
        self.vignette = os.path.join(self.dir, "gs99_demo")
        os.makedirs(self.vignette)
        with open(os.path.join(self.vignette, "gs99_ascent.json"), "w") as handle:
            json.dump({"L": 8, "perf_dir": "x", "output_file_name": ""}, handle)
        open(os.path.join(self.vignette, "gs99_actions.yaml"), "w").close()
        self.binary = os.path.join(self.dir, "gray-scott")
        with open(self.binary, "w") as handle:
            handle.write("#!/bin/sh\n")
        os.chmod(self.binary, 0o755)

    def test_replaces_its_own_run_directory(self):
        work = os.path.join(self.dir, "run")
        self.assertEqual(gs_vignette.prepare_and_run(self.args(work)), 0)
        open(os.path.join(work, "old.png"), "w").close()
        self.assertEqual(gs_vignette.prepare_and_run(self.args(work)), 0)
        self.assertFalse(os.path.exists(os.path.join(work, "old.png")))
        self.assertTrue(os.path.isfile(os.path.join(work, "ascent_actions.yaml")))

    def test_refuses_to_delete_a_directory_it_did_not_make(self):
        work = os.path.join(self.dir, "precious")
        os.makedirs(work)
        open(os.path.join(work, "data.bin"), "w").close()
        with self.assertRaises(SystemExit):
            gs_vignette.prepare_and_run(self.args(work))
        self.assertTrue(os.path.isfile(os.path.join(work, "data.bin")))

    def test_set_needs_json(self):
        work = os.path.join(self.dir, "run")
        with self.assertRaisesRegex(SystemExit, "quote a string"):
            gs_vignette.prepare_and_run(self.args(work, set=["output_file_name=foo"]))
        self.assertEqual(
            gs_vignette.prepare_and_run(
                self.args(work, set=['output_file_name="foo"'])
            ),
            0,
        )


class RunOwnership(Temp):
    def test_a_live_launch_is_protected(self):
        work = os.path.join(self.dir, "run")
        os.makedirs(work)
        # A process whose command line names the launcher, as a real one does.
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)", "gs_vignette.py"]
        )
        try:
            with open(os.path.join(work, gs_vignette.RUN_MARKER), "w") as handle:
                json.dump({"host": socket.gethostname(), "pid": child.pid}, handle)
            self.assertEqual(gs_vignette.run_owner(work), child.pid)
        finally:
            child.kill()
            child.wait()
        self.assertIsNone(gs_vignette.run_owner(work))

    def test_a_reused_pid_is_not_an_owner(self):
        # The recorded PID now belongs to something that is not a launcher.
        work = os.path.join(self.dir, "run")
        os.makedirs(work)
        child = subprocess.Popen(["sleep", "30"])
        try:
            with open(os.path.join(work, gs_vignette.RUN_MARKER), "w") as handle:
                json.dump({"host": socket.gethostname(), "pid": child.pid}, handle)
            if os.path.isdir("/proc"):
                self.assertIsNone(gs_vignette.run_owner(work))
        finally:
            child.kill()
            child.wait()

    def test_another_host_or_old_marker_is_not_an_owner(self):
        work = os.path.join(self.dir, "run")
        os.makedirs(work)
        with open(os.path.join(work, gs_vignette.RUN_MARKER), "w") as handle:
            json.dump({"host": "elsewhere", "pid": os.getppid()}, handle)
        self.assertIsNone(gs_vignette.run_owner(work))
        with open(os.path.join(work, gs_vignette.RUN_MARKER), "w") as handle:
            handle.write("made by an older launcher\n")
        self.assertIsNone(gs_vignette.run_owner(work))


class PostHoc(Temp):
    """The post hoc step gs02 uses: pvbatch from the build's ParaView, run
    after the simulation, its status and time in posthoc_launch.json."""

    def setUp(self):
        super(PostHoc, self).setUp()
        self.vignette = os.path.join(self.dir, "gs99_demo")
        os.makedirs(self.vignette)
        with open(os.path.join(self.vignette, "gs99_pvti.json"), "w") as handle:
            json.dump({"L": 8, "perf_dir": "x"}, handle)
        open(os.path.join(self.vignette, "gs99_posthoc.py"), "w").close()
        # A build whose CMakeCache names a ParaView with a fake pvbatch.
        self.build = os.path.join(self.dir, "build")
        install = os.path.join(self.dir, "pv")
        os.makedirs(os.path.join(install, "bin"))
        os.makedirs(self.build)
        with open(os.path.join(self.build, "CMakeCache.txt"), "w") as handle:
            handle.write(
                "VTK_DIR:UNINITIALIZED={0}/lib/cmake/paraview-6.2/vtk\n".format(install)
            )
        self.binary = self.script(
            os.path.join(self.build, "gray-scott"), "exit ${SIM_RC:-0}"
        )
        self.pvbatch = self.script(
            os.path.join(install, "bin", "pvbatch"), "exit ${POST_RC:-0}"
        )

    def script(self, path, body):
        with open(path, "w") as handle:
            handle.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        return path

    def run_variant(self, sim_rc=0, post_rc=0, catalyst_lib=None, pvbatch=None):
        work = os.path.join(self.dir, "run")
        args = types.SimpleNamespace(
            vignette_dir=self.vignette,
            variant="pvti",
            ranks=1,
            work=work,
            # "env" runs the rest of the command, so the fake programs run.
            launcher="env SIM_RC={0} POST_RC={1}".format(sim_rc, post_rc),
            gs_bin=self.binary,
            catalyst_lib=catalyst_lib,
            pvbatch=pvbatch,
            set=None,
        )
        old = os.environ.pop("GS_PVBATCH", None)
        try:
            return gs_vignette.prepare_and_run(args), work
        finally:
            if old is not None:
                os.environ["GS_PVBATCH"] = old

    def test_pvbatch_comes_from_the_build(self):
        old = os.environ.pop("GS_PVBATCH", None)
        try:
            self.assertEqual(gs_vignette.paraview_tool(self.binary), self.pvbatch)
        finally:
            if old is not None:
                os.environ["GS_PVBATCH"] = old

    def test_pvbatch_comes_from_the_catalyst_library_named(self):
        # An install without its build tree: --catalyst-lib is all there is.
        os.remove(os.path.join(self.build, "CMakeCache.txt"))
        lib = os.path.join(self.dir, "pv", "lib", "catalyst")
        os.makedirs(lib, exist_ok=True)
        with clean_env("CATALYST_LIB", "GS_CATALYST_LIB_PATH"):
            status, work = self.run_variant(catalyst_lib=lib)
        self.assertEqual(status, 0)
        launch = gs_vignette.read_json(os.path.join(work, "posthoc_launch.json"))
        self.assertEqual(launch["pvbatch"], self.pvbatch)

    def test_the_order_pvbatch_is_looked_for(self):
        # Each place named here has one; the first that is given wins.
        found = {}
        for place in ("flag", "variable", "library"):
            root = os.path.join(self.dir, place)
            os.makedirs(os.path.join(root, "bin"))
            os.makedirs(os.path.join(root, "lib", "catalyst"))
            found[place] = self.script(os.path.join(root, "bin", "pvbatch"), "exit 0")
        library = os.path.join(self.dir, "library", "lib", "catalyst")

        def look(explicit=None):
            return gs_vignette.paraview_tool(self.binary, "pvbatch", explicit, library)

        with clean_env("CATALYST_LIB", "GS_CATALYST_LIB_PATH", "GS_PVBATCH"):
            os.environ["GS_PVBATCH"] = found["variable"]
            self.assertEqual(look(found["flag"]), found["flag"])
            self.assertEqual(look(), found["variable"])
            del os.environ["GS_PVBATCH"]
            self.assertEqual(look(), self.pvbatch)  # the build's own ParaView
            os.remove(os.path.join(self.build, "CMakeCache.txt"))
            self.assertEqual(look(), found["library"])
        _, work = self.run_variant(pvbatch=found["flag"])
        launch = gs_vignette.read_json(os.path.join(work, "posthoc_launch.json"))
        self.assertEqual(launch["pvbatch"], found["flag"])

    def test_records_status_and_time(self):
        status, work = self.run_variant()
        self.assertEqual(status, 0)
        launch = gs_vignette.read_json(os.path.join(work, "posthoc_launch.json"))
        self.assertEqual(launch["status"], 0)
        self.assertEqual(launch["pvbatch"], self.pvbatch)
        self.assertGreaterEqual(launch["wall_s"], 0.0)

    def test_launch_record_has_the_exit_status(self):
        status, work = self.run_variant(sim_rc=4)
        self.assertEqual(
            gs_vignette.read_json(os.path.join(work, gs_vignette.LAUNCH_RECORD)),
            {"status": 4},
        )

    def test_failed_pvbatch_fails_the_run(self):
        status, work = self.run_variant(post_rc=3)
        self.assertEqual(status, 3)
        self.assertEqual(
            gs_vignette.read_json(os.path.join(work, "posthoc_launch.json"))["status"],
            3,
        )

    def test_no_post_hoc_after_a_failed_simulation(self):
        status, work = self.run_variant(sim_rc=5)
        self.assertEqual(status, 5)
        self.assertFalse(os.path.exists(os.path.join(work, "posthoc_launch.json")))


class CatalystExport(Temp):
    """gs03's export variant: before the simulation, pvbatch exports a
    Catalyst script from the vignette's saved ParaView state (what the GUI's
    File > Save Catalyst State does), on one rank through the site launcher,
    and the simulation runs that script."""

    def setUp(self):
        super(CatalystExport, self).setUp()
        self.vignette = os.path.join(self.dir, "gs99_demo")
        os.makedirs(self.vignette)
        with open(os.path.join(self.vignette, "gs99_catalyst.json"), "w") as handle:
            json.dump(
                {
                    "L": 8,
                    "perf_dir": "x",
                    "catalyst_script_path": "",
                    "catalyst_lib_path": "",
                },
                handle,
            )
        open(os.path.join(self.vignette, "gs99_export.py"), "w").close()
        open(os.path.join(self.vignette, "gs99_pipeline.pvsm"), "w").close()
        self.catalyst_lib = os.path.join(self.dir, "pv", "lib", "catalyst")
        os.makedirs(self.catalyst_lib)
        self.calls = os.path.join(self.dir, "calls")
        # The fake programs log their ranks (from the launcher) and argv.
        self.binary = self.script(
            os.path.join(self.dir, "gray-scott"),
            'echo "sim $RANKS $*" >> {0}; exit ${{SIM_RC:-0}}'.format(self.calls),
        )
        self.pvbatch = self.script(
            os.path.join(self.dir, "pv", "bin", "pvbatch"),
            'echo "pvbatch $RANKS $*" >> {0}\n'
            'while [ $# -gt 0 ]; do [ "$1" = --output ] && out=$2; shift; done\n'
            '[ "${{EXPORT_WRITES:-1}}" = 1 ] && echo "# exported" > "$out"\n'
            "exit ${{EXPORT_RC:-0}}".format(self.calls),
        )

    def script(self, path, body):
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path, "w") as handle:
            handle.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        return path

    def run_export(self, ranks=4, **env):
        work = os.path.join(self.dir, "run")
        launcher = "env RANKS={ranks} " + " ".join(
            "{0}={1}".format(k, v) for k, v in sorted(env.items())
        )
        args = types.SimpleNamespace(
            vignette_dir=self.vignette,
            variant="export",
            ranks=ranks,
            work=work,
            launcher=launcher,
            gs_bin=self.binary,
            catalyst_lib=self.catalyst_lib,
            pvbatch=self.pvbatch,
            set=None,
        )
        return gs_vignette.prepare_and_run(args), work

    def calls_made(self):
        if not os.path.isfile(self.calls):
            return []
        with open(self.calls) as handle:
            return handle.read().splitlines()

    def test_the_simulation_runs_the_exported_script(self):
        status, work = self.run_export()
        self.assertEqual(status, 0)
        settings = gs_vignette.read_json(os.path.join(work, "settings.json"))
        exported = os.path.join(work, "gs99_catalyst.py")
        self.assertEqual(settings["catalyst_script_path"], exported)
        self.assertEqual(settings["catalyst_lib_path"], self.catalyst_lib)
        self.assertTrue(os.path.isfile(exported))
        self.assertEqual(settings["L"], 8)  # from gs99_catalyst.json

    def test_export_runs_first_on_one_rank_with_the_state(self):
        self.run_export(ranks=4)
        calls = self.calls_made()
        self.assertEqual(len(calls), 2)
        export, sim = calls
        work = os.path.join(self.dir, "run")
        self.assertTrue(export.startswith("pvbatch 1 "), export)
        self.assertIn(os.path.join(self.vignette, "gs99_export.py"), export)
        self.assertIn(
            "--state " + os.path.join(self.vignette, "gs99_pipeline.pvsm"), export
        )
        self.assertIn("--output " + os.path.join(work, "gs99_catalyst.py"), export)
        self.assertTrue(sim.startswith("sim 4 "), sim)

    def test_records_the_export(self):
        status, work = self.run_export()
        launch = gs_vignette.read_json(os.path.join(work, gs_vignette.EXPORT_RECORD))
        self.assertEqual(launch["status"], 0)
        self.assertEqual(launch["pvbatch"], self.pvbatch)
        self.assertEqual(launch["script"], os.path.join(work, "gs99_catalyst.py"))
        self.assertGreaterEqual(launch["wall_s"], 0.0)

    def test_failed_export_skips_the_simulation(self):
        status, work = self.run_export(EXPORT_RC=3)
        self.assertEqual(status, 3)
        self.assertEqual([c.split()[0] for c in self.calls_made()], ["pvbatch"])
        launch = gs_vignette.read_json(os.path.join(work, gs_vignette.EXPORT_RECORD))
        self.assertEqual(launch["status"], 3)
        # No simulation, so no simulation exit status to record.
        self.assertFalse(os.path.exists(os.path.join(work, gs_vignette.LAUNCH_RECORD)))

    def test_missing_export_files_stop_before_anything_runs(self):
        os.remove(os.path.join(self.vignette, "gs99_pipeline.pvsm"))
        with self.assertRaisesRegex(SystemExit, "gs99_pipeline.pvsm"):
            self.run_export()
        self.assertEqual(self.calls_made(), [])
        launch = gs_vignette.read_json(
            os.path.join(self.dir, "run", gs_vignette.EXPORT_RECORD)
        )
        self.assertIsNone(launch["script"])
        self.assertIn("gs99_pipeline.pvsm", launch["error"])

    def test_no_catalyst_library_stops_before_the_export(self):
        # Found after a 3 s export, the missing library would leave a
        # successful export record and a run that never started.
        self.catalyst_lib = os.path.join(self.dir, "no-such-dir")
        with self.assertRaisesRegex(SystemExit, "Catalyst"):
            self.run_export()
        self.assertEqual(self.calls_made(), [])
        launch = gs_vignette.read_json(
            os.path.join(self.dir, "run", gs_vignette.EXPORT_RECORD)
        )
        self.assertIsNone(launch["script"])
        self.assertIn("Catalyst", launch["error"])

    def test_pvbatch_comes_from_the_catalyst_library_named(self):
        # An install without its build tree, given only --catalyst-lib: the
        # export needs the pvbatch of that ParaView. --pvbatch still wins.
        named = self.pvbatch
        other = self.script(os.path.join(self.dir, "other", "pvbatch"), "exit 4")
        with clean_env("CATALYST_LIB", "GS_CATALYST_LIB_PATH", "GS_PVBATCH"):
            for given, found, expected in ((None, named, 0), (other, other, 4)):
                with self.subTest(pvbatch=given):
                    self.pvbatch = given
                    status, work = self.run_export()
                    self.assertEqual(status, expected)
                    launch = gs_vignette.read_json(
                        os.path.join(work, gs_vignette.EXPORT_RECORD)
                    )
                    self.assertEqual(launch["pvbatch"], found)

    def test_no_pvbatch_is_recorded(self):
        os.remove(self.pvbatch)
        with self.assertRaises(SystemExit):
            self.run_export()
        launch = gs_vignette.read_json(
            os.path.join(self.dir, "run", gs_vignette.EXPORT_RECORD)
        )
        self.assertIsNone(launch["script"])
        self.assertIn("pvbatch", launch["error"])

    def test_a_launcher_that_cannot_start_is_recorded(self):
        # Without the record the verdict could only say it is missing.
        missing = os.path.join(self.dir, "no-such-launcher")
        with mock.patch.object(
            gs_vignette, "launcher_command", return_value=[missing]
        ), self.assertRaisesRegex(SystemExit, "no-such-launcher"):
            self.run_export()
        launch = gs_vignette.read_json(
            os.path.join(self.dir, "run", gs_vignette.EXPORT_RECORD)
        )
        self.assertIsNone(launch["script"])
        self.assertIn("no-such-launcher", launch["error"])

    def test_export_that_writes_no_script_skips_the_simulation(self):
        # pvbatch can exit 0 after a Python error in some builds; the script
        # is the evidence the export worked.
        status, work = self.run_export(EXPORT_WRITES=0)
        self.assertNotEqual(status, 0)
        self.assertEqual([c.split()[0] for c in self.calls_made()], ["pvbatch"])
        launch = gs_vignette.read_json(os.path.join(work, gs_vignette.EXPORT_RECORD))
        self.assertEqual(launch["status"], 0)
        self.assertIsNone(launch["script"])


def load_gs03():
    import importlib.util

    path = os.path.join(
        ROOT, "In_Situ_Vignettes", "gs03_guiToCatalyst", "gs03_validate.py"
    )
    spec = importlib.util.spec_from_file_location("gs03_validate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Gs03Export(Temp):
    """gs03 judges the export before the run it feeds: a failed export is
    its own failure, named, and does not stop the verdict."""

    def setUp(self):
        super(Gs03Export, self).setUp()
        self.gs03 = load_gs03()
        self.ctx = FakeContext()
        self.run = os.path.join(self.dir, "export_np1")
        os.makedirs(self.run)

    def record(self, status=0, script=True):
        path = os.path.join(self.run, "gs03_catalyst.py")
        if script:
            with open(path, "w") as handle:
                handle.write("# exported\n")
        with open(os.path.join(self.run, gs_vignette.EXPORT_RECORD), "w") as handle:
            json.dump(
                {
                    "status": status,
                    "wall_s": 1.5,
                    "pvbatch": "/pv/bin/pvbatch",
                    "script": path if script else None,
                },
                handle,
            )

    def test_a_good_export_passes(self):
        self.record()
        with mock.patch.object(self.ctx, "log", create=True) as log:
            self.assertTrue(self.gs03.judge_export(self.ctx, self.run))
        self.assertEqual(self.ctx.assertions[0][1], True)
        # Which ParaView exported it: a site's modules file can choose.
        self.assertIn("/pv/bin/pvbatch", str(log.call_args))

    def test_a_failed_export_names_its_log(self):
        self.record(status=3, script=False)
        self.assertFalse(self.gs03.judge_export(self.ctx, self.run))
        name, passed, detail = self.ctx.assertions[0]
        self.assertFalse(passed)
        self.assertIn("exit status 3", detail)
        self.assertIn("/pv/bin/pvbatch", detail)
        self.assertIn("export.log", detail)

    def test_a_moved_run_directory_still_passes(self):
        # The record's path is where the script was written; judge the run
        # directory as it is now.
        self.record()
        moved = os.path.join(self.dir, "moved")
        shutil.move(self.run, moved)
        self.assertTrue(self.gs03.judge_export(self.ctx, moved))

    def test_no_script_fails(self):
        self.record(status=0, script=False)
        self.assertFalse(self.gs03.judge_export(self.ctx, self.run))

    def test_no_record_fails(self):
        self.assertFalse(self.gs03.judge_export(self.ctx, self.run))
        self.assertIn(gs_vignette.EXPORT_RECORD, self.ctx.assertions[0][2])

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w") as handle:
            handle.write(text)
        return path

    def test_same_script_is_noted(self):
        a = self.write("a.py", "x = 1\ny = 2\n")
        b = self.write("b.py", "x = 1\ny = 2\n")
        self.assertTrue(self.gs03.note_script_difference(self.ctx, a, b))
        self.assertIn("same", self.ctx.notes[0])

    def test_different_script_names_the_first_line(self):
        a = self.write("a.py", "x = 1\ny = 2\nz = 3\n")
        b = self.write("b.py", "x = 1\ny = 5\nz = 3\n")
        self.assertFalse(self.gs03.note_script_difference(self.ctx, a, b))
        self.assertIn("line 2", self.ctx.notes[0])
        # A note, never an assertion: the pictures are the test.
        self.assertEqual(self.ctx.assertions, [])

    def test_gs01_baseline_prefers_the_machine_one(self):
        root = os.path.join(self.dir, "Baseline")
        os.makedirs(os.path.join(root, "box"))
        shared = self.write("Baseline/gs01_firstInSituImage_catalyst.png", "")
        machine = self.write("Baseline/box/gs01_firstInSituImage_catalyst.png", "")
        self.assertEqual(self.gs03.gs01_baseline("box", root), machine)
        self.assertEqual(self.gs03.gs01_baseline("other", root), shared)
        self.assertEqual(self.gs03.gs01_baseline("", root), shared)
        os.remove(shared)
        self.assertIsNone(self.gs03.gs01_baseline("", root))

    def test_the_real_gs01_baseline_exists(self):
        self.assertTrue(os.path.isfile(self.gs03.gs01_baseline("")))

    def settings(self, script):
        with open(os.path.join(self.run, "settings.json"), "w") as handle:
            json.dump({"catalyst_script_path": script}, handle)

    def test_the_export_run_used_the_exported_script(self):
        self.record()
        # Also when --set names it from the run directory, where the
        # simulation reads it, and after that directory has moved.
        for used in (os.path.join(self.run, "gs03_catalyst.py"), "gs03_catalyst.py"):
            with self.subTest(used=used):
                self.settings(used)
                self.assertTrue(self.gs03.judge_script_used(self.ctx, self.run))
        self.settings(os.path.join(self.run, "gs03_catalyst.py"))
        moved = os.path.join(self.dir, "moved")
        shutil.move(self.run, moved)
        self.assertTrue(self.gs03.judge_script_used(self.ctx, moved))

    def test_an_export_run_of_another_runs_script_fails(self):
        # The same file name, from another rank count or an older sweep.
        self.record()
        other = os.path.join(self.dir, "export_np2", "gs03_catalyst.py")
        os.makedirs(os.path.dirname(other))
        shutil.copy(os.path.join(self.run, "gs03_catalyst.py"), other)
        for used in (other, ""):
            with self.subTest(used=used):
                self.settings(used)
                self.assertFalse(self.gs03.judge_script_used(self.ctx, self.run))

    def test_an_export_run_of_the_checked_in_script_fails(self):
        # Every picture check would pass, comparing a script with itself.
        self.record()
        self.settings(self.gs03.CHECKED_IN_SCRIPT)
        self.assertFalse(self.gs03.judge_script_used(self.ctx, self.run))

    def test_one_variant_that_cannot_be_judged_does_not_hide_the_other(self):
        self.record(status=3, script=False)
        broken = os.path.join(self.dir, "catalyst_np1")
        os.makedirs(broken)  # no performance record: judge_run raises
        out = os.path.join(self.dir, "out")
        status = self.gs03.main(
            [
                "--ranks",
                "1",
                "--run",
                "catalyst=" + broken,
                "--run",
                "export=" + self.run,
                "--sim-status",
                "catalyst=0",
                "--sim-status",
                "export=3",
                "--output-dir",
                out,
                "--testing-dir",
                out,
                "--no-metrics",
            ]
        )
        self.assertNotEqual(status, 0)
        text = json.dumps(
            gs_vignette.read_json(os.path.join(out, "gs03_guiToCatalyst_results.json"))
        )
        self.assertIn("export: ParaView exported a Catalyst script", text)
        self.assertIn("catalyst: judged", text)

    def test_an_export_record_and_its_script_must_both_be_good(self):
        good = os.path.join(self.run, "gs03_catalyst.py")
        for name, change in (
            ("status", lambda d: d.update(status=3)),
            ("script", lambda d: d.update(script=None)),
            ("file", lambda d: os.remove(good)),
        ):
            with self.subTest(broken=name):
                self.record()
                path = os.path.join(self.run, gs_vignette.EXPORT_RECORD)
                launch = gs_vignette.read_json(path)
                change(launch)
                with open(path, "w") as handle:
                    json.dump(launch, handle)
                self.assertFalse(self.gs03.judge_export(self.ctx, self.run))

    def picture(self, name, colour):
        path = os.path.join(self.dir, name)
        Image.new("RGB", (40, 30), colour).save(path)
        return path

    def verdict(self, script=None, runs=("catalyst", "export"), **pictures):
        """The whole verdict, main(), on two runs whose simulation checks are
        stood in for: what each run drew, and gs01's baseline, are given.
        Returns its status and the names of the assertions that failed."""
        if Image is None:
            self.skipTest("needs Pillow")
        self.record()
        self.settings(script or os.path.join(self.run, "gs03_catalyst.py"))
        colours = dict(catalyst="red", export="red", gs01="red")
        colours.update(pictures)
        drawn = {k: self.picture(k + ".png", c) for k, c in colours.items()}
        gs = self.gs03.gs_vignette

        def judge_run(ctx, args, variant):
            return {"run_dir": args.runs[variant], "expected": [0]}

        def judge_images(ctx, variant, run_dir, pattern, expected):
            return [drawn[variant]], drawn[variant]

        out = os.path.join(self.dir, "out")
        argv = ["--ranks", "1", "--output-dir", out, "--testing-dir", out]
        for variant in runs:
            argv += ["--run", variant + "=" + self.run]
            argv += ["--sim-status", variant + "=0"]
        with mock.patch.object(gs, "judge_run", judge_run), mock.patch.object(
            gs, "judge_images", judge_images
        ), mock.patch.object(gs, "judge_final_image") as final, mock.patch.object(
            gs, "log_cost"
        ), mock.patch.object(
            gs, "timing_row", return_value={}
        ), mock.patch.object(
            gs, "write_timings"
        ), mock.patch.object(
            self.gs03, "gs01_baseline", return_value=drawn["gs01"]
        ):
            status = self.gs03.main(argv + ["--no-metrics"])
        # Each run's own baseline and rank-count (seam) checks.
        self.judged_final = [call[0] for call in final.call_args_list]
        results = gs_vignette.read_json(
            os.path.join(out, "gs03_guiToCatalyst_results.json")
        )
        return status, [a["name"] for a in results["assertions"] if not a.get("passed")]

    def test_the_verdict_passes_when_everything_is_right(self):
        self.assertEqual(self.verdict(), (0, []))
        self.assertEqual(len(self.judged_final), 2)
        for variant, given in zip(("catalyst", "export"), self.judged_final):
            self.assertIn(variant, given)

    def test_the_verdict_fails_when_the_checked_in_script_ran(self):
        status, failed = self.verdict(script=self.gs03.CHECKED_IN_SCRIPT)
        self.assertNotEqual(status, 0)
        self.assertEqual(len(failed), 1, failed)
        self.assertIn("ran the script it exported", failed[0])

    def test_the_verdict_fails_when_a_picture_differs(self):
        # From gs01's baseline (both runs), and from each other.
        status, failed = self.verdict(gs01="blue")
        self.assertNotEqual(status, 0)
        self.assertEqual(len(failed), 2, failed)
        self.assertTrue(all("gs01" in name for name in failed), failed)
        status, failed = self.verdict(export="blue")
        self.assertNotEqual(status, 0)
        self.assertTrue(any("the same picture" in n for n in failed), failed)

    def test_the_verdict_refuses_another_variant(self):
        # Alone: beside another run it would fail for want of an export.
        status, _ = self.verdict(runs=("pvti",), pvti="red")
        self.assertNotEqual(status, 0)

    def test_a_failed_export_still_writes_a_verdict(self):
        self.record(status=3, script=False)
        out = os.path.join(self.dir, "out")
        status = self.gs03.main(
            [
                "--ranks",
                "1",
                "--run",
                "export=" + self.run,
                "--sim-status",
                "export=3",
                "--output-dir",
                out,
                "--testing-dir",
                out,
                "--no-metrics",
            ]
        )
        self.assertNotEqual(status, 0)
        results = gs_vignette.read_json(
            os.path.join(out, "gs03_guiToCatalyst_results.json")
        )
        text = json.dumps(results)
        self.assertIn("export: ParaView exported a Catalyst script", text)
        # Judged as a failed export, not as a crash in the simulation checks.
        self.assertNotIn("simulation exited cleanly", text)


def load_gs05():
    import importlib.util

    path = os.path.join(
        ROOT, "In_Situ_Vignettes", "gs05_dataReduction", "gs05_validate.py"
    )
    spec = importlib.util.spec_from_file_location("gs05_validate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    import h5py
except ImportError:  # pragma: no cover
    h5py = None


class Gs05SavedSlices(Temp):
    """gs05 reads its saved slices back. Ascent writes one domain file per
    rank beside a .root index, but with one rank it puts the mesh in the
    .root file itself, and the index's blueprint_index group has the same
    names as a mesh without the values; both caught the first reader."""

    def setUp(self):
        super(Gs05SavedSlices, self).setUp()
        self.gs05 = load_gs05()

    def write_mesh(self, group, points):
        values = group.create_group("coordsets/coords/values")
        values["x"] = [p[0] for p in points]
        values["y"] = [p[1] for p in points]
        values["z"] = [p[2] for p in points]
        group["fields/u/values"] = [p[3] for p in points]
        group["fields/v/values"] = [p[4] for p in points]

    def index(self, handle):
        # What Ascent's .root holds besides the mesh: names, no values.
        idx = handle.create_group("blueprint_index/mesh")
        idx.create_group("coordsets/coords")
        idx.create_group("fields/u")

    @unittest.skipIf(h5py is None, "needs h5py")
    def test_ascent_one_rank_mesh_in_root(self):
        with h5py.File(
            os.path.join(self.dir, "gs05_slice.cycle_000900.root"), "w"
        ) as h:
            self.index(h)
            self.write_mesh(h.create_group("mesh"), [(0.0, 0.1, 3.150000047, 1.0, 0.5)])
        steps = self.gs05.saved_steps(self.dir, "ascent")
        self.assertEqual(list(steps), [900])
        points, zs, _ = self.gs05.read_slice(steps[900], "ascent")
        self.assertEqual(points, {(0, 1): {(1.0, 0.5)}})
        self.assertEqual(zs, {3.15})

    @unittest.skipIf(h5py is None, "needs h5py")
    def test_ascent_domains_beside_root(self):
        with h5py.File(
            os.path.join(self.dir, "gs05_slice.cycle_000100.root"), "w"
        ) as h:
            self.index(h)
        os.makedirs(os.path.join(self.dir, "gs05_slice.cycle_000100"))
        for rank, x in ((0, 0.0), (1, 0.1)):
            path = os.path.join(
                self.dir, "gs05_slice.cycle_000100", "domain_{0:06d}.hdf5".format(rank)
            )
            with h5py.File(path, "w") as h:
                self.write_mesh(h.create_group("mesh"), [(x, 0.0, 3.15, 1.0, 0.2)])
        steps = self.gs05.saved_steps(self.dir, "ascent")
        self.assertEqual(len(steps[100]), 3)
        points, _, _ = self.gs05.read_slice(steps[100], "ascent")
        self.assertEqual(set(points), {(0, 0), (1, 0)})

    def test_compare_slices(self):
        ctx = FakeContext()
        owned = {(0, 0), (1, 0)}
        a = {(0, 0): {(1.0, 0.5)}, (1, 0): {(1.0, 0.25)}}
        same = {(0, 0): {(1.0, 0.5 + 1e-15)}, (1, 0): {(1.0, 0.25)}}
        self.assertTrue(
            self.gs05.compare_slices(ctx, "same", a, same, owned, "x", 1e-12)
        )
        off = {(0, 0): {(1.0, 0.5 + 1e-9)}, (1, 0): {(1.0, 0.25)}}
        self.assertFalse(
            self.gs05.compare_slices(ctx, "off", a, off, owned, "x", 1e-12)
        )
        part = {(0, 0): {(1.0, 0.5)}}
        self.assertFalse(
            self.gs05.compare_slices(ctx, "part", a, part, owned, "y", 1e-12)
        )
        self.assertIn("1 of the plane's 2 points missing from y", ctx.assertions[-1][2])

    def test_catalyst_csv_and_disagreeing_copies(self):
        with open(os.path.join(self.dir, "gs05_slice_001000.csv"), "w") as handle:
            handle.write('"u","v","xyz:0","xyz:1","xyz:2"\n')
            handle.write("1.0,0.5,0.2,0.3,3.15\n")
            handle.write("1.0,0.6,0.2,0.3,3.15\n")  # a second rank's copy, different
        open(os.path.join(self.dir, "gs05_slice_001000.csv.bak"), "w").close()
        steps = self.gs05.saved_steps(self.dir, "catalyst")
        self.assertEqual(list(steps), [1000])
        points, _, _ = self.gs05.read_slice(steps[1000], "catalyst")
        self.assertEqual(points[(2, 3)], {(1.0, 0.5), (1.0, 0.6)})

    def test_off_grid_and_nonfinite_points(self):
        # Rounding to an index would put x = 0.22 on grid point 2, and
        # max() would skip a NaN: both are reported instead.
        with open(os.path.join(self.dir, "gs05_slice_000900.csv"), "w") as handle:
            handle.write('"u","v","xyz:0","xyz:1","xyz:2"\n')
            handle.write("1.0,0.5,0.2,0.3,3.15\n")
            handle.write("1.0,0.5,0.22,0.4,3.15\n")
            handle.write("nan,0.5,0.3,0.3,3.15\n")
            handle.write("1.0,0.5,0.4,0.3000004,3.15\n")  # within precision
        steps = self.gs05.saved_steps(self.dir, "catalyst")
        points, _, problems = self.gs05.read_slice(steps[900], "catalyst")
        self.assertEqual(sorted(points), [(2, 3), (4, 3)])
        self.assertEqual(problems["off_grid"], [(0.22, 0.4)])
        self.assertEqual(problems["nonfinite"], [(0.3, 0.3)])

    def test_ascent_tolerance(self):
        # Ascent's slice height differs by ~1e-7 between z-blocks (8 ranks):
        # its values differ by under 1e-9, inside Ascent's tolerance but not
        # Catalyst's.
        tol = self.gs05.VALUE_TOLERANCE
        self.assertLess(tol["catalyst"], 6.8e-10)
        self.assertGreater(tol["ascent"], 6.8e-10)
        self.assertAlmostEqual(
            self.gs05.copy_spread({(1.0, 0.5), (1.0, 0.5 + 3.8e-10)}),
            3.8e-10,
            delta=1e-15,
        )

    def test_empty_slice_does_not_abort(self):
        # Every saved point invalid: coverage fails, and the verdict goes on
        # to the image checks instead of raising on an empty range.
        perf = os.path.join(self.dir, "perf", "r")
        os.makedirs(os.path.join(perf, "steps"))
        meta = {"mpi": {"ranks": 1}, "problem": {"steps": 1, "plotgap": 1, "L": 2}}
        with open(os.path.join(perf, "metadata.json"), "w") as h:
            json.dump(meta, h)
        with open(os.path.join(perf, "summary.json"), "w") as h:
            json.dump({"loop_wall_s": 1.0}, h)
        with open(os.path.join(perf, "steps", "node_00000.jsonl"), "w") as h:
            h.write(json.dumps(step(0, 0, 0.001, 0.1, 10)) + "\n")
        with open(os.path.join(self.dir, "gs05_slice_000000.csv"), "w") as h:
            h.write('"u","v","xyz:0","xyz:1","xyz:2"\n')
            h.write("nan,nan,0.0,0.0,3.15\n")
        out = os.path.join(self.dir, "out")
        self.gs05.main(
            [
                "--ranks",
                "1",
                "--run",
                "catalyst=" + self.dir,
                "--sim-status",
                "catalyst=0",
                "--output-dir",
                out,
                "--testing-dir",
                out,
                "--no-metrics",
            ]
        )
        with open(os.path.join(out, "gs05_dataReduction_results.json")) as h:
            text = json.dumps(json.load(h))
        self.assertIn("catalyst: drew at least one image", text)

    def test_nan_never_matches(self):
        a = {(0, 0): {(float("nan"), 0.5)}}
        b = {(0, 0): {(1.0, 0.5)}}
        self.assertEqual(self.gs05.max_difference(a, b, {(0, 0)}), float("inf"))


class PerfRecord(Temp):
    def test_one_record(self):
        os.makedirs(os.path.join(self.dir, "perf", "a"))
        open(os.path.join(self.dir, "perf", "a", "metadata.json"), "w").close()
        self.assertTrue(gs_vignette.perf_record(self.dir).endswith("a"))

    def test_reused_run_directory_is_refused(self):
        for name in ("a", "b"):
            os.makedirs(os.path.join(self.dir, "perf", name))
            open(os.path.join(self.dir, "perf", name, "metadata.json"), "w").close()
        with self.assertRaisesRegex(RuntimeError, "found 2"):
            gs_vignette.perf_record(self.dir)


class Settings(Temp):
    def test_overrides_known_keys_only(self):
        template = os.path.join(self.dir, "t.json")
        with open(template, "w") as handle:
            json.dump({"L": 64, "perf_dir": "x"}, handle)
        out = os.path.join(self.dir, "s.json")
        gs_vignette.write_settings(template, out, {"perf_dir": "perf"})
        with open(out) as handle:
            self.assertEqual(json.load(handle), {"L": 64, "perf_dir": "perf"})
        with self.assertRaises(SystemExit):
            gs_vignette.write_settings(template, out, {"no_such_key": 1})

    def test_launcher(self):
        self.assertEqual(
            gs_vignette.launcher_command("mpiexec", 4), ["mpiexec", "-n", "4"]
        )
        self.assertEqual(gs_vignette.launcher_command("srun", 2), ["srun", "-n", "2"])
        self.assertEqual(
            gs_vignette.launcher_command("srun --ntasks={ranks} --cpu-bind=cores", 8),
            ["srun", "--ntasks=8", "--cpu-bind=cores"],
        )


class CatalystLibrary(Temp):
    def test_from_the_build_cmake_cache(self):
        install = os.path.join(self.dir, "pv", "lib")
        os.makedirs(os.path.join(install, "catalyst"))
        build = os.path.join(self.dir, "build")
        os.makedirs(build)
        with open(os.path.join(build, "CMakeCache.txt"), "w") as handle:
            handle.write(
                "catalyst_DIR:UNINITIALIZED={0}/cmake/catalyst-2.0\n".format(install)
            )
        with clean_env("CATALYST_LIB", "GS_CATALYST_LIB_PATH"):
            found = gs_vignette.catalyst_library_dir(os.path.join(build, "gray-scott"))
        self.assertEqual(found, os.path.join(install, "catalyst"))

    def test_no_library_stops(self):
        with clean_env("CATALYST_LIB", "GS_CATALYST_LIB_PATH"):
            with self.assertRaises(SystemExit):
                gs_vignette.catalyst_library_dir(os.path.join(self.dir, "gray-scott"))

    def test_site_install_variable(self):
        # A site install has no CMakeCache beside it; its MODULES.sh exports
        # GS_CATALYST_LIB_PATH, and pvbatch is found beside that ParaView.
        install = os.path.join(self.dir, "pv")
        catalyst = os.path.join(install, "lib", "catalyst")
        os.makedirs(catalyst)
        os.makedirs(os.path.join(install, "bin"))
        pvbatch = os.path.join(install, "bin", "pvbatch")
        with open(pvbatch, "w") as handle:
            handle.write("#!/bin/sh\n")
        os.chmod(pvbatch, 0o755)
        binary = os.path.join(self.dir, "install", "gray-scott")
        with clean_env("CATALYST_LIB", "GS_CATALYST_LIB_PATH", "GS_PVBATCH"):
            os.environ["GS_CATALYST_LIB_PATH"] = catalyst
            self.assertEqual(gs_vignette.catalyst_library_dir(binary), catalyst)
            self.assertEqual(gs_vignette.paraview_tool(binary), pvbatch)
            # CATALYST_LIB still wins.
            other = os.path.join(self.dir, "other")
            os.makedirs(other)
            os.environ["CATALYST_LIB"] = other
            self.assertEqual(gs_vignette.catalyst_library_dir(binary), other)

    def test_no_binary_stops(self):
        old = os.environ.pop("GS_BIN", None)
        try:
            with self.assertRaises(SystemExit):
                gs_vignette.gs_binary(None)
        finally:
            if old is not None:
                os.environ["GS_BIN"] = old


class BinaryLookup(unittest.TestCase):
    """--gs-bin, then GS_BIN_<VARIANT>, then GS_BIN (one build per backend
    where two backends cannot share a process, as on Shaheen)."""

    NAMES = ("GS_BIN", "GS_BIN_ASCENT", "GS_BIN_CATALYST", "GS_BIN_PVTI")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.saved = {name: os.environ.pop(name, None) for name in self.NAMES}
        self.bins = {}
        for name in ("flag", "general", "ascent", "catalyst"):
            path = os.path.join(self.dir, name)
            with open(path, "w") as handle:
                handle.write("#!/bin/sh\n")
            os.chmod(path, 0o755)
            self.bins[name] = path

    def tearDown(self):
        for name, value in self.saved.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
        shutil.rmtree(self.dir)

    def test_order(self):
        os.environ["GS_BIN"] = self.bins["general"]
        os.environ["GS_BIN_ASCENT"] = self.bins["ascent"]
        os.environ["GS_BIN_CATALYST"] = self.bins["catalyst"]
        lookup = gs_vignette.gs_binary
        self.assertEqual(lookup(None, "ascent"), self.bins["ascent"])
        self.assertEqual(lookup(None, "catalyst"), self.bins["catalyst"])
        # No GS_BIN_PVTI: the general binary.
        self.assertEqual(lookup(None, "pvti"), self.bins["general"])
        self.assertEqual(lookup(None), self.bins["general"])
        # The flag beats every variable.
        self.assertEqual(lookup(self.bins["flag"], "ascent"), self.bins["flag"])

    def test_variant_binary_alone(self):
        # A per-backend site need not set GS_BIN at all.
        os.environ["GS_BIN_ASCENT"] = self.bins["ascent"]
        self.assertEqual(gs_vignette.gs_binary(None, "ascent"), self.bins["ascent"])
        with self.assertRaises(SystemExit) as caught:
            gs_vignette.gs_binary(None, "catalyst")
        self.assertIn("GS_BIN_CATALYST or GS_BIN", str(caught.exception))

    def test_export_variant_runs_the_catalyst_binary(self):
        # gs03's export variant runs Catalyst: on a site with one build per
        # backend it must not fall back to GS_BIN (which may be Ascent's).
        os.environ["GS_BIN"] = self.bins["general"]
        os.environ["GS_BIN_CATALYST"] = self.bins["catalyst"]
        self.assertEqual(gs_vignette.gs_binary(None, "export"), self.bins["catalyst"])
        del os.environ["GS_BIN"], os.environ["GS_BIN_CATALYST"]
        with self.assertRaises(SystemExit) as caught:
            gs_vignette.gs_binary(None, "export")
        self.assertIn("GS_BIN_CATALYST or GS_BIN", str(caught.exception))

    def test_bad_variant_binary_names_its_variable(self):
        os.environ["GS_BIN"] = self.bins["general"]
        os.environ["GS_BIN_CATALYST"] = os.path.join(self.dir, "missing")
        # A wrong per-variant path stops; it does not fall back to GS_BIN.
        with self.assertRaises(SystemExit) as caught:
            gs_vignette.gs_binary(None, "catalyst")
        self.assertIn("GS_BIN_CATALYST=", str(caught.exception))


class FakeContext(object):
    name = "gs99_demo_ascent"

    def __init__(self):
        self.notes, self.metrics, self.assertions = [], {}, []

    def log(self, message):
        pass

    def add_metric(self, key, value):
        self.metrics[key] = value

    def assert_true(self, name, condition, detail=""):
        self.assertions.append((name, bool(condition), detail))
        return bool(condition)


@unittest.skipIf(Image is None, "needs Pillow")
class Images(Temp):
    def setUp(self):
        super(Images, self).setUp()
        # These tests make their own Testing/Baseline; a VV_BASELINE_DIR in
        # the caller's environment would point check_baseline elsewhere.
        self.saved_baseline_dir = os.environ.pop("VV_BASELINE_DIR", None)

    def tearDown(self):
        if self.saved_baseline_dir is not None:
            os.environ["VV_BASELINE_DIR"] = self.saved_baseline_dir
        super(Images, self).tearDown()

    def image(self, path, colour, noisy=False):
        img = Image.new("RGB", (64, 48), colour)
        if noisy:
            for x in range(64):
                for y in range(48):
                    img.putpixel((x, y), (x * 4, y * 5, (x + y) % 256))
        img.save(path)
        return path

    def test_blank(self):
        self.assertTrue(
            gs_vignette.image_is_blank(
                self.image(os.path.join(self.dir, "b.png"), (0, 0, 0))
            )
        )
        self.assertFalse(
            gs_vignette.image_is_blank(
                self.image(os.path.join(self.dir, "n.png"), (0, 0, 0), True)
            )
        )

    def test_images_for_the_wrong_steps_fail(self):
        # Right count, wrong steps: 850 in place of 800.
        for step_number in (0, 850, 900):
            self.image(
                os.path.join(self.dir, "gs99_ascent_{0:06d}.png".format(step_number)),
                (0, 0, 0),
                True,
            )
        ctx = FakeContext()
        _, last = gs_vignette.judge_images(
            ctx, "ascent", self.dir, "gs99_ascent_*.png", [0, 800, 900]
        )
        verdicts = {name: (ok, detail) for name, ok, detail in ctx.assertions}
        self.assertTrue(verdicts["ascent: one image per output step"][0])
        ok, detail = verdicts["ascent: an image for each output step"]
        self.assertFalse(ok)
        self.assertIn("missing steps [800]; unexpected [850]", detail)
        self.assertTrue(last.endswith("gs99_ascent_000900.png"))

    def test_final_image_is_the_last_step(self):
        # Ordered by step, not by name: past step 999999 the names widen.
        for step_number in (999900, 1000000):
            self.image(
                os.path.join(self.dir, "gs99_ascent_{0:06d}.png".format(step_number)),
                (0, 0, 0),
                True,
            )
        ctx = FakeContext()
        _, last = gs_vignette.judge_images(
            ctx, "ascent", self.dir, "gs99_ascent_*.png", [999900, 1000000]
        )
        self.assertTrue(last.endswith("gs99_ascent_1000000.png"))
        self.assertTrue(all(ok for _, ok, _ in ctx.assertions))

    def test_reference_final_image_by_step(self):
        # The reference run's final image is chosen as this run's is: by
        # step, so 1000000 comes after 999900 in both.
        for step_number in (999900, 1000000):
            open(
                os.path.join(self.dir, "gs99_ascent_{0:06d}.png".format(step_number)),
                "w",
            ).close()
        found = gs_vignette.final_image(
            gs_vignette.sorted_images(self.dir, "gs99_ascent_*.png")
        )
        self.assertTrue(found.endswith("gs99_ascent_1000000.png"))

    def test_a_missing_reference_picture_is_named_as_such(self):
        _, verify = gs_vignette.import_harness()
        ctx = FakeContext()
        image = self.image(os.path.join(self.dir, "a.png"), (0, 0, 0), True)
        self.assertFalse(gs_vignette.compare_final(ctx, verify, "x", None, image))
        detail = ctx.assertions[0][2]
        self.assertIn("no reference picture", detail)
        ctx = FakeContext()
        gs_vignette.compare_final(ctx, verify, "x", image, None)
        self.assertIn("no picture from this run", ctx.assertions[0][2])

    def test_a_reference_run_that_drew_nothing_fails(self):
        # The comparison was asked for and not made, so it cannot pass; the
        # message sends the reader to the run that drew nothing.
        _, verify = gs_vignette.import_harness()
        reference = os.path.join(self.dir, "ref")
        os.makedirs(reference)
        image = self.image(os.path.join(self.dir, "a.png"), (0, 0, 0), True)
        ctx = FakeContext()
        self.assertFalse(
            gs_vignette.check_reference_run(
                ctx, verify, "ascent", reference, image, "gs99_*.png"
            )
        )
        (name, passed, detail), *others = ctx.assertions
        self.assertEqual((passed, others), (False, []))
        self.assertIn("other rank count", name)
        self.assertIn(reference, detail)
        self.assertIn("its own verdict", detail)

    def test_the_final_image_is_checked_against_the_reference_run(self):
        # The call every gs verdict makes, not only the check it leads to.
        _, verify = gs_vignette.import_harness()
        image = self.image(os.path.join(self.dir, "a.png"), (0, 0, 0), True)
        ctx = FakeContext()
        args = self.baseline_args()
        args.reference_runs = {"ascent": os.path.join(self.dir, "typo")}
        for variant, checked in (("ascent", 1), ("catalyst", 0)):
            with self.subTest(variant=variant):
                ctx.assertions = []
                with mock.patch.object(ctx, "image_path", lambda n: n, create=True):
                    with mock.patch.object(shutil, "copy"), mock.patch.object(
                        gs_vignette, "check_baseline"
                    ):
                        gs_vignette.judge_final_image(
                            ctx, verify, self.dir, args, variant, image, "*.png"
                        )
                self.assertEqual(len(ctx.assertions), checked, ctx.assertions)
                self.assertFalse(any(passed for _, passed, _ in ctx.assertions))

    def test_a_reference_run_that_does_not_exist_fails(self):
        _, verify = gs_vignette.import_harness()
        image = self.image(os.path.join(self.dir, "a.png"), (0, 0, 0), True)
        ctx = FakeContext()
        self.assertFalse(
            gs_vignette.check_reference_run(
                ctx, verify, "ascent", os.path.join(self.dir, "typo"), image, "*.png"
            )
        )
        self.assertIn("typo", ctx.assertions[0][2])

    def baseline_args(self, machine=""):
        return types.SimpleNamespace(baseline_machine=machine)

    def test_no_baseline_is_a_note(self):
        _, verify = gs_vignette.import_harness()
        ctx = FakeContext()
        out = self.image(
            os.path.join(self.dir, "gs99_demo_ascent.png"), (0, 0, 0), True
        )
        self.assertIsNone(
            gs_vignette.check_baseline(
                ctx, verify, self.dir, self.baseline_args(), out, "ascent"
            )
        )
        self.assertEqual(ctx.assertions, [])
        self.assertTrue(any("no baseline" in n for n in ctx.notes))

    def test_differing_baseline_fails_and_machine_wins(self):
        _, verify = gs_vignette.import_harness()
        base = os.path.join(self.dir, "Testing", "Baseline")
        os.makedirs(os.path.join(base, "site-a"))
        os.makedirs(os.path.join(self.dir, "output"))
        out = self.image(
            os.path.join(self.dir, "output", "gs99_demo_ascent.png"), (0, 0, 0), True
        )
        self.image(os.path.join(base, "gs99_demo_ascent.png"), (255, 255, 255))
        shutil.copy(out, os.path.join(base, "site-a", "gs99_demo_ascent.png"))

        ctx = FakeContext()
        self.assertFalse(
            gs_vignette.check_baseline(
                ctx, verify, self.dir, self.baseline_args(), out, "ascent"
            )
        )
        ctx = FakeContext()
        self.assertTrue(
            gs_vignette.check_baseline(
                ctx, verify, self.dir, self.baseline_args("site-a"), out, "ascent"
            )
        )
        # A renderer-dependent status is never a metric: metrics are gated.
        self.assertEqual(ctx.metrics, {})
        self.assertTrue(ctx.assertions[0][0].startswith("ascent: "))


class ValidatorArgs(unittest.TestCase):
    def test_runs_by_variant(self):
        args = gs_vignette.validator_args(
            "gs99_demo",
            "test",
            [
                "--run",
                "ascent=/a",
                "--run",
                "catalyst=/c",
                "--sim-status",
                "ascent=0",
                "--reference-run",
                "catalyst=/r",
                "--ranks",
                "2",
            ],
        )
        self.assertEqual(args.runs, {"ascent": "/a", "catalyst": "/c"})
        self.assertEqual(args.sim_status, {"ascent": 0})
        self.assertEqual(args.reference_runs, {"catalyst": "/r"})

    def test_an_option_for_a_variant_that_is_not_judged_is_refused(self):
        # Ignored, a mistyped variant would pass without its seam check.
        for option, value in (("--reference-run", "/r"), ("--sim-status", "0")):
            with self.subTest(option=option):
                with self.assertRaisesRegex(SystemExit, option + ".*catalyst"):
                    gs_vignette.validator_args(
                        "gs99_demo",
                        "test",
                        ["--run", "ascent=/a", option, "catalyst=" + value],
                    )

    def test_a_variant_given_twice_is_refused(self):
        with self.assertRaises(SystemExit):
            gs_vignette.validator_args(
                "gs99_demo", "test", ["--run", "ascent=/a", "--run", "ascent=/b"]
            )

    def test_unknown_variant_is_refused(self):
        with self.assertRaises(SystemExit):
            gs_vignette.validator_args("gs99_demo", "test", ["--run", "kombyne=/k"])


class ExitStatus(Temp):
    """The verdict needs the simulation's exit status: from --sim-status, or
    the launcher's launch.json. Unknown is a failure, never a pass."""

    def run_judge(
        self, sim_status, record, numbers=(0, 1), check="simulation exited cleanly"
    ):
        os.makedirs(os.path.join(self.dir, "perf", "r", "steps"))
        meta = {"mpi": {"ranks": 1}, "problem": {"steps": 2, "plotgap": 1}}
        with open(os.path.join(self.dir, "perf", "r", "metadata.json"), "w") as h:
            json.dump(meta, h)
        with open(os.path.join(self.dir, "perf", "r", "summary.json"), "w") as h:
            json.dump({"loop_wall_s": 1.0}, h)
        with open(
            os.path.join(self.dir, "perf", "r", "steps", "node_00000.jsonl"), "w"
        ) as h:
            for number in numbers:
                h.write(json.dumps(step(0, number, 0.001, 0.1, 10)) + "\n")
        if record is not None:
            with open(os.path.join(self.dir, gs_vignette.LAUNCH_RECORD), "w") as h:
                json.dump({"status": record}, h)
        args = types.SimpleNamespace(
            runs={"ascent": self.dir},
            sim_status={} if sim_status is None else {"ascent": sim_status},
            ranks=1,
        )
        ctx = FakeContext()
        gs_vignette.judge_run(ctx, args, "ascent")
        return {name: ok for name, ok, _ in ctx.assertions}["ascent: " + check]

    def test_status_sources(self):
        self.assertTrue(self.run_judge(0, None))
        shutil.rmtree(os.path.join(self.dir, "perf"))
        self.assertFalse(self.run_judge(None, None))  # unknown fails
        shutil.rmtree(os.path.join(self.dir, "perf"))
        self.assertFalse(self.run_judge(None, 3))  # from launch.json
        shutil.rmtree(os.path.join(self.dir, "perf"))
        os.remove(os.path.join(self.dir, gs_vignette.LAUNCH_RECORD))
        self.assertTrue(self.run_judge(None, 0))

    def test_truncated_step_log_fails(self):
        # The settings ask for 2 steps; a log that ends after step 0 on a
        # record boundary parses, and its timings would cover half the run.
        check = "every step has a performance record"
        self.assertFalse(self.run_judge(0, None, numbers=(0,), check=check))
        shutil.rmtree(os.path.join(self.dir, "perf"))
        self.assertTrue(self.run_judge(0, None, numbers=(0, 1), check=check))


class TimingCsv(unittest.TestCase):
    def test_columns_and_missing_average(self):
        run = {
            "variant": "catalyst",
            "stats": {
                "sim_s_per_step": 0.0015,
                "vis_s_per_step": None,
                "vis_first_s": 1.9,
            },
        }
        row = gs_vignette.timing_row(run, 4, 123.0)
        self.assertEqual(tuple(row), gs_vignette.TIMING_COLUMNS)
        self.assertEqual(row["vis_s_per_step"], "")
        self.assertEqual(row["bytes_written"], 123)

    def test_incomplete_run_has_no_timings(self):
        # A run whose step log is cut short: no averages over part of it.
        run = {
            "variant": "ascent",
            "complete": False,
            "stats": {
                "sim_s_per_step": 0.0015,
                "vis_s_per_step": 0.1,
                "vis_first_s": 1.9,
            },
        }
        row = gs_vignette.timing_row(run, 4, 123.0)
        for column in ("sim_s_per_step", "vis_s_per_step", "vis_first_step_s"):
            self.assertEqual(row[column], "")
        self.assertEqual(row["bytes_written"], 123)


def load_gs02():
    import importlib.util

    path = os.path.join(
        ROOT, "In_Situ_Vignettes", "gs02_postHocVsInSitu", "gs02_validate.py"
    )
    spec = importlib.util.spec_from_file_location("gs02_validate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Gs02Costs(Temp):
    """gs02's cost table needs pvbatch's record. When pvbatch never ran, its
    own check fails; the costs must not raise and take the in situ checks
    down with them."""

    def run_record(self, complete=True):
        return {
            "run_dir": self.dir,
            "complete": complete,
            "stats": {"vis_total_s": 0.5},
            "summary": {"loop_wall_s": 3.0},
        }

    def test_incomplete_log_has_no_write_time(self):
        # A step log cut short holds only some output calls: their sum is
        # not the run's write time, so it is not reported (as timing_row).
        gs02 = load_gs02()
        run = self.run_record(complete=False)
        posthoc = gs02.posthoc_costs(run, {"status": 0, "wall_s": 4.0})
        insitu = gs02.insitu_costs(run, [])
        self.assertIsNone(posthoc["write_s"])
        self.assertIsNone(insitu["write_s"])
        self.assertEqual(posthoc["posthoc_s"], 4.0)

    def test_report_shows_missing_write_time(self):
        gs02 = load_gs02()
        lines = []

        class Ctx:
            def log(self, text):
                lines.append(text)

        run = self.run_record(complete=False)
        gs02.report(
            Ctx(),
            gs02.posthoc_costs(run, {"status": 0, "wall_s": 4.0}),
            gs02.insitu_costs(self.run_record(), []),
        )
        row = next(line for line in lines if "output calls" in line)
        self.assertEqual(row.split()[-2:], ["-", "0.50"])

    def test_no_pvbatch_record(self):
        self.assertIsNone(load_gs02().posthoc_costs(self.run_record(), None))

    def test_failed_pvbatch_has_no_costs(self):
        # pvbatch exited non-zero: some pictures may exist, but not every
        # one, so there is no "start to every picture".
        self.assertIsNone(
            load_gs02().posthoc_costs(self.run_record(), {"status": 1, "wall_s": 4.0})
        )

    def test_costs(self):
        with open(os.path.join(self.dir, "gs-0900.pvti"), "w") as handle:
            handle.write("x" * 10)
        costs = load_gs02().posthoc_costs(
            self.run_record(), {"status": 0, "wall_s": 4.0}
        )
        self.assertEqual(costs["bytes"], 10)
        self.assertEqual(costs["posthoc_s"], 4.0)
        self.assertEqual(costs["picture_s"], 7.0)
        self.assertEqual(costs["write_s"], 0.5)

    def test_one_way_alone_is_refused(self):
        # The verdict is the comparison: a pvti run alone must not pass.
        out = os.path.join(self.dir, "out")
        status = load_gs02().main(
            [
                "--ranks",
                "1",
                "--run",
                "pvti=" + self.dir,
                "--sim-status",
                "pvti=0",
                "--output-dir",
                out,
                "--testing-dir",
                out,
                "--no-metrics",
            ]
        )
        self.assertNotEqual(status, 0)
        with open(os.path.join(out, "gs02_postHocVsInSitu_results.json")) as handle:
            self.assertIn("catalyst", json.dumps(json.load(handle)))


class PerfReportSchema(unittest.TestCase):
    """The report script reads every schema the logger writes (CodeRabbit
    on #266: version 5 was "not understood")."""

    def test_report_knows_the_loggers_schema(self):
        import importlib.util
        import re

        gs = os.path.join(ROOT, "Miniapps", "gray-scott")
        with open(os.path.join(gs, "common", "perf_logger.hpp")) as handle:
            version = int(re.search(r"kSchemaVersion = (\d+);", handle.read()).group(1))
        spec = importlib.util.spec_from_file_location(
            "perf_report", os.path.join(gs, "scripts", "perf_report.py")
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.SCHEMA_VERSIONS, set(range(1, version + 1)))


class StartupMarksTimeout(Temp):
    """A launch that runs past the start-up test's timeout, or whose script
    is stopped, leaves no process behind (CodeRabbit on #266: killing
    mpiexec alone left its ranks running into later tests)."""

    SCRIPT = os.path.join(
        ROOT, "Miniapps", "gray-scott", "tests", "startup", "startup_marks.py"
    )
    # A rank: a process group of its own, as Open MPI gives each rank, and
    # SIGTERM ignored, so only the SIGKILL that follows stops it. Each
    # process the launch starts leaves "<role>.<pid>" in $GS_TEST_PIDS.
    RANK = (
        "import os, signal, time; os.setpgid(0, 0); "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "open(os.path.join(os.environ['GS_TEST_PIDS'], 'rank.%d' % os.getpid()), 'w'); "
        "time.sleep(60)"
    )
    SLEEPER = 'sleep 60 & touch "$GS_TEST_PIDS/rank.$!"; '
    PYRANK = '"$GS_TEST_PYTHON" -c "{0}" & '.format(RANK)

    def setUp(self):
        super().setUp()
        if not os.path.isdir("/proc/self"):
            self.skipTest("needs /proc")
        import importlib.util

        spec = importlib.util.spec_from_file_location("startup_marks", self.SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        # Short, for launches whose processes start at once (sh, sleep).
        self.module.LAUNCH_TIMEOUT_S = 3
        self.module.TERM_GRACE_S = 1
        self.module.PIPE_WAIT_S = 1
        self.pids = os.path.join(self.dir, "pids")
        os.mkdir(self.pids)
        for name, value in (
            ("GS_TEST_PYTHON", sys.executable),
            ("GS_TEST_PIDS", self.pids),
        ):
            os.environ[name] = value
            self.addCleanup(os.environ.pop, name, None)

        self.scripts = []

    def tearDown(self):
        # A driver still running after a failed assertion is asked to stop
        # its launch first; then whatever is listed goes, before Temp
        # removes the directory that lists them.
        import signal

        for script in self.scripts:
            if script.poll() is None:
                script.send_signal(signal.SIGTERM)
                try:
                    script.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    script.kill()
                    script.wait()
        self.kill_listed()
        super().tearDown()

    def listed(self, role):
        return [
            int(name.split(".")[1])
            for name in os.listdir(self.pids)
            if name.startswith(role + ".")
        ]

    def kill_listed(self):
        for pid in self.listed("rank") + self.listed("escaped"):
            if self.alive(pid):
                os.kill(pid, 9)

    @staticmethod
    def alive(pid):
        try:
            with open("/proc/{0}/stat".format(pid)) as handle:
                return handle.read().split(")")[-1].split()[0] != "Z"
        except OSError:
            return False

    def left_running(self):
        """The ranks still running 5 s after the launch was stopped."""
        import time

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if not any(self.alive(pid) for pid in self.listed("rank")):
                return []
            time.sleep(0.05)
        return [pid for pid in self.listed("rank") if self.alive(pid)]

    def launch(self, script):
        """Run script as the launch until it times out; returns the FAIL
        message and how long launch_and_wait took."""
        import time

        started = time.monotonic()
        with self.assertRaises(SystemExit) as caught:
            self.module.launch_and_wait(["sh", "-c", script], "launch", self.dir)
        took = time.monotonic() - started
        message = str(caught.exception.code)
        self.assertIn(
            "launch did not exit within {0} s".format(self.module.LAUNCH_TIMEOUT_S),
            message,
        )
        return message, took

    # sh waits until both ranks have listed themselves.
    READY = 'until [ "$(ls "$GS_TEST_PIDS" | wc -l)" -ge 2 ]; do sleep 0.05; done; '

    def test_timeout_kills_the_whole_launch(self):
        # Time for the Python rank to start on a loaded runner, so it is
        # up (and ignoring SIGTERM) when the timeout comes.
        self.module.LAUNCH_TIMEOUT_S = 6
        message, took = self.launch(
            self.SLEEPER + self.PYRANK + self.READY + "echo said >&2; wait"
        )
        self.assertIn("said", message)
        self.assertEqual(len(self.listed("rank")), 2)
        self.assertEqual(self.left_running(), [], "ranks still run after the timeout")
        self.assertLess(took, 30, "the clean-up took too long")

    def test_the_launcher_is_asked_to_stop_first(self):
        # srun and mpiexec pass SIGTERM on to ranks a SIGKILL would strand
        # (under srun they are not in the launcher's session at all).
        message, took = self.launch(
            "trap 'echo got TERM; exit 1' TERM; " + self.SLEEPER + "wait"
        )
        self.assertIn("got TERM", message)
        self.assertEqual(self.left_running(), [])

    def test_a_held_pipe_does_not_hang_the_failure(self):
        # A helper that left the session (setsid) still holds the output.
        if shutil.which("setsid") is None:
            self.skipTest("needs setsid")
        message, took = self.launch(
            'setsid sleep 60 & touch "$GS_TEST_PIDS/escaped.$!"; echo said; sleep 60'
        )
        self.assertLess(took, 30, "waited for the escaped helper's pipe")
        self.assertIn("still held open", message)
        # What was read before the kill is kept.
        self.assertIn("said", message)

    # Runs launch_and_wait in a script of its own; argv: startup_marks.py,
    # the launch, its directory, then "nohup" to start with SIGHUP ignored.
    DRIVER = (
        "import importlib.util, os, signal, sys; "
        "signal.signal(signal.SIGINT, signal.default_int_handler); "
        "signal.signal(signal.SIGTERM, signal.SIG_DFL); "
        "signal.signal(signal.SIGHUP, signal.SIG_DFL); "
        "sys.argv[4:] and signal.signal(signal.SIGHUP, signal.SIG_IGN); "
        "spec = importlib.util.spec_from_file_location('m', sys.argv[1]); "
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
        "m.TERM_GRACE_S = float(os.environ.get('GS_TEST_GRACE_S', 1)); "
        "m.LAUNCH_TIMEOUT_S = float(os.environ.get('GS_TEST_LAUNCH_S', 60)); "
        "m.launch_and_wait(['sh', '-c', sys.argv[2]], 'launch', sys.argv[3])"
    )

    def start_script(self, *extra, **env):
        """Start the driver; returns it once both ranks are running."""
        import time

        for name in os.listdir(self.pids):
            os.remove(os.path.join(self.pids, name))
        script = subprocess.Popen(
            [sys.executable, "-c", self.DRIVER, self.SCRIPT]
            + [self.SLEEPER + self.PYRANK + "wait", self.dir]
            + list(extra),
            env=dict(os.environ, **env),
        )
        self.scripts.append(script)
        deadline = time.monotonic() + 30
        while len(self.listed("rank")) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(self.listed("rank")), 2)
        return script

    def stop_script(self, script, sig, code=None):
        """Signal the driver; it must exit with code (128 + sig unless
        given) and leave no rank running."""
        script.send_signal(sig)
        try:
            got = script.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.fail("the script did not stop on signal {0}".format(sig))
        self.assertEqual(got, 128 + sig if code is None else code)
        self.assertEqual(
            self.left_running(), [], "ranks outlive signal {0}".format(sig)
        )

    def comm(self, pid):
        try:
            with open("/proc/{0}/comm".format(pid)) as handle:
                return handle.read().strip()
        except OSError:
            return ""

    def test_a_stopped_script_stops_its_launch(self):
        # timeout(1), a cancelled CI job or a closed terminal signals the
        # script; its launch, in a session of its own, must stop with it.
        import signal

        for sig in (signal.SIGTERM, signal.SIGHUP):
            self.stop_script(self.start_script(), sig)
        # Ctrl-C: KeyboardInterrupt after the clean-up; Python then ends
        # the process by SIGINT itself.
        self.stop_script(self.start_script(), signal.SIGINT, -signal.SIGINT)

    def test_a_signal_during_clean_up(self):
        # The launch times out; its clean-up sends SIGTERM, which ends the
        # sleep rank at once, then waits 5 s for the Python rank, which
        # ignores it. A signal in that time is kept and ends the script
        # after the clean-up, unless the script started with it ignored.
        import signal
        import time

        cases = (
            (signal.SIGTERM, (), None),
            (signal.SIGHUP, ("nohup",), 1),  # ignored: the FAIL exit
        )
        for sig, extra, code in cases:
            script = self.start_script(
                *extra, GS_TEST_LAUNCH_S="8", GS_TEST_GRACE_S="5"
            )
            sleeper = [p for p in self.listed("rank") if self.comm(p) == "sleep"]
            self.assertEqual(len(sleeper), 1)
            deadline = time.monotonic() + 20
            while self.alive(sleeper[0]) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(self.alive(sleeper[0]), "the clean-up did not start")
            self.stop_script(script, sig, code)

    def test_a_signal_while_the_launch_starts(self):
        # A signal that arrives while Popen is starting the launch, before
        # launch_and_wait holds it, must still stop the launch.
        import signal
        import threading
        import time

        if threading.current_thread() is not threading.main_thread():
            self.skipTest("signal handlers need the main thread")
        real = self.module.subprocess.Popen

        def popen(*args, **kwargs):
            import time

            started = real(*args, **kwargs)
            deadline = time.monotonic() + 20
            while not self.listed("rank") and time.monotonic() < deadline:
                time.sleep(0.02)
            os.kill(os.getpid(), signal.SIGTERM)
            return started

        fake = types.SimpleNamespace(**vars(self.module.subprocess))
        fake.Popen = popen
        self.module.subprocess = fake
        self.module.LAUNCH_TIMEOUT_S = 30
        started = time.monotonic()
        with self.assertRaises(SystemExit) as caught:
            self.module.launch_and_wait(
                ["sh", "-c", self.SLEEPER + "wait"], "launch", self.dir
            )
        # Acted on once the launch is held, not left for the timeout.
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)
        self.assertEqual(len(self.listed("rank")), 1)
        self.assertEqual(self.left_running(), [])

    def test_a_signal_before_popen_fails(self):
        # A signal recorded while Popen runs, which then fails (no such
        # launcher), still ends the script as that signal.
        import signal
        import threading

        if threading.current_thread() is not threading.main_thread():
            self.skipTest("signal handlers need the main thread")

        def popen(*args, **kwargs):
            os.kill(os.getpid(), signal.SIGTERM)
            raise FileNotFoundError("no such launcher")

        fake = types.SimpleNamespace(**vars(self.module.subprocess))
        fake.Popen = popen
        self.module.subprocess = fake
        with self.assertRaises(SystemExit) as caught:
            self.module.launch_and_wait(["mpiexec"], "launch", self.dir)
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)

    def test_a_signal_as_the_launch_ends(self):
        # A signal recorded after the launch exited, before the handlers
        # are put back, still ends the script.
        import signal
        import threading

        if threading.current_thread() is not threading.main_thread():
            self.skipTest("signal handlers need the main thread")
        real = self.module.subprocess.CompletedProcess

        def completed(*args, **kwargs):
            os.kill(os.getpid(), signal.SIGTERM)
            return real(*args, **kwargs)

        fake = types.SimpleNamespace(**vars(self.module.subprocess))
        fake.CompletedProcess = completed
        self.module.subprocess = fake
        with self.assertRaises(SystemExit) as caught:
            self.module.launch_and_wait(["true"], "launch", self.dir)
        self.assertEqual(caught.exception.code, 128 + signal.SIGTERM)

    def test_an_ignored_signal_stays_ignored(self):
        # Under nohup a hang-up must not end the script or its launch.
        import signal
        import time

        script = self.start_script("nohup")
        script.send_signal(signal.SIGHUP)
        time.sleep(1)
        self.assertIsNone(script.poll(), "SIGHUP ended a script started under nohup")
        self.assertTrue(all(map(self.alive, self.listed("rank"))))
        self.stop_script(script, signal.SIGTERM)


class SiteScriptModules(Temp):
    """A site script must stop when its build's MODULES.sh refuses (the
    Ibex one returns 1 for the wrong ParaView install), before run_local.sh
    can replace any run directory (CodeRabbit on #250)."""

    def test_refusing_modules_stops_every_site_script(self):
        vignettes = os.path.join(ROOT, "In_Situ_Vignettes")
        scripts = sorted(
            os.path.join(root, name)
            for root, _, names in os.walk(vignettes)
            for name in names
            if name.startswith("gs") and name.endswith("_runScript.sbat")
        )
        self.assertGreaterEqual(len(scripts), 6)
        build = os.path.join(self.dir, "build")
        os.makedirs(build)
        gs_bin = os.path.join(build, "gray-scott")
        open(gs_bin, "w").close()
        with open(os.path.join(build, "MODULES.sh"), "w") as handle:
            handle.write("return 1\n")
        for script in scripts:
            with self.subTest(script=os.path.relpath(script, vignettes)):
                work = tempfile.mkdtemp(dir=self.dir)
                prefix = os.path.basename(script).split("_")[0]
                # Just what the script checks for, and a run_local.sh that
                # leaves a mark if the sweep starts.
                open(os.path.join(work, prefix + "_validate.py"), "w").close()
                marker = os.path.join(work, "sweep_started")
                with open(os.path.join(work, "run_local.sh"), "w") as handle:
                    handle.write("#!/bin/bash\ntouch {0}\n".format(marker))
                os.chmod(os.path.join(work, "run_local.sh"), 0o755)
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith(("GS_", "VV_"))
                }
                env.update(GS_BIN=gs_bin, SLURM_SUBMIT_DIR=work)
                proc = subprocess.run(
                    ["bash", script],
                    cwd=work,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertFalse(
                    os.path.exists(marker),
                    "the sweep started with a refused MODULES.sh",
                )


class Gs03SiteScripts(Temp):
    """gs03 runs only the Catalyst build. It must run in that build's own
    environment, chosen as gs01 chooses it: GS_MODULES_CATALYST, then the
    MODULES.sh beside GS_BIN_CATALYST; GS_MODULES belongs to GS_BIN."""

    VIGNETTE = os.path.join(ROOT, "In_Situ_Vignettes", "gs03_guiToCatalyst")
    EXPORTS = "export GS_BIN=/another/gray-scott GS_BIN_CATALYST=/another/gray-scott\n"

    def setUp(self):
        if Image is None:
            self.skipTest("run_local.sh needs Pillow")
        super(Gs03SiteScripts, self).setUp()
        self.other = self.build("other", "export LOADED=${LOADED:-}other,\n")
        self.catalyst = self.build("catalyst", "export LOADED=${LOADED:-}catalyst,\n")
        self.own = os.path.join(self.dir, "own.sh")
        with open(self.own, "w") as handle:
            handle.write(self.EXPORTS + "export LOADED=${LOADED:-}own,\n")
        self.log = os.path.join(self.dir, "log")

    def build(self, name, modules):
        build = os.path.join(self.dir, name)
        os.makedirs(build)
        open(os.path.join(build, "gray-scott"), "w").close()
        # As a site's own MODULES files do (sites/kw61316), it reads a
        # variable that may be unset and names the binary it was made for,
        # which is not always the one asked for.
        with open(os.path.join(build, "MODULES.sh"), "w") as handle:
            handle.write("ignored=$NOT_SET\n" + self.EXPORTS + modules)
        return os.path.join(build, "gray-scott")

    def tree(self):
        """run_local.sh in a tree whose launcher and verdict only log what
        they were given and exit as told."""
        root = tempfile.mkdtemp(dir=self.dir)
        vignette = os.path.join(root, "gs03_guiToCatalyst")
        os.makedirs(os.path.join(root, "common"))
        os.makedirs(vignette)
        shutil.copy(os.path.join(self.VIGNETTE, "run_local.sh"), vignette)
        for path, name in (
            (os.path.join(root, "common", "gs_vignette.py"), "SIM"),
            (os.path.join(vignette, "gs03_validate.py"), "VERDICT"),
        ):
            with open(path, "w") as handle:
                handle.write(
                    "import json, os, sys\n"
                    "e, a = os.environ, sys.argv\n"
                    "given = a[a.index('--gs-bin') + 1] if '--gs-bin' in a else ''\n"
                    "with open({0!r}, 'a') as f:\n"
                    "    f.write(json.dumps([{1!r}, e.get('LOADED', ''), "
                    "given or e.get('GS_BIN_CATALYST') or e.get('GS_BIN'), a[1:]]) "
                    "+ '\\n')\n"
                    "sys.exit(int(e.get('{1}_RC', 0)))\n".format(self.log, name)
                )
        return vignette

    def run_script(self, script, cwd, **env):
        """Run a script; returns its result and the launches and verdicts."""
        if os.path.exists(self.log):
            os.remove(self.log)
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GS_", "VV_", "SLURM_")) and k != "LOADED"
        }
        clean.update(env, GS_PYTHON=sys.executable, SLURM_SUBMIT_DIR=cwd)
        proc = subprocess.run(
            ["bash", script],
            cwd=cwd,
            env=clean,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=60,
        )
        if not os.path.exists(self.log):
            return proc, []
        with open(self.log) as handle:
            return proc, [json.loads(line) for line in handle]

    def cases(self):
        """(environment, modules loaded, binary run) of each set-up."""
        return (
            (dict(GS_BIN=self.other), "other,", self.other),
            (dict(GS_BIN=self.other, GS_MODULES=self.own), "own,", self.other),
            (dict(GS_BIN_CATALYST=self.catalyst), "catalyst,", self.catalyst),
            (
                dict(GS_BIN=self.other, GS_BIN_CATALYST=self.catalyst),
                "catalyst,",
                self.catalyst,
            ),
            # GS_MODULES is the Ascent build's here.
            (
                dict(
                    GS_BIN=self.other,
                    GS_MODULES=self.own,
                    GS_BIN_CATALYST=self.catalyst,
                ),
                "catalyst,",
                self.catalyst,
            ),
            (
                dict(GS_BIN_CATALYST=self.catalyst, GS_MODULES_CATALYST=self.own),
                "own,",
                self.catalyst,
            ),
            # GS_BIN too, when the file exports a GS_BIN of its own.
            (dict(GS_BIN=self.other, GS_MODULES_CATALYST=self.own), "own,", self.other),
        )

    def test_each_set_up_loads_the_binarys_own_modules_once(self):
        for site in ("ibex", "shaheen"):
            for env, loaded, binary in self.cases():
                with self.subTest(site=site, env=sorted(env)):
                    script = "gs03_{0}_runScript.sbat".format(site)
                    proc, calls = self.run_script(
                        os.path.join(self.VIGNETTE, script), self.tree(), **env
                    )
                    self.assertEqual(proc.returncode, 0, proc.stdout)
                    sims = [c for c in calls if c[0] == "SIM"]
                    self.assertEqual(len(sims), 6)  # 3 rank counts, 2 variants
                    self.assertEqual({(c[1], c[2]) for c in sims}, {(loaded, binary)})

    def test_a_refusing_modules_file_stops_before_the_sweep(self):
        refuses = self.build("refuses", "return 1\n")
        for site in ("ibex", "shaheen"):
            with self.subTest(site=site):
                proc, calls = self.run_script(
                    os.path.join(self.VIGNETTE, "gs03_{0}_runScript.sbat".format(site)),
                    self.tree(),
                    GS_BIN=self.other,
                    GS_BIN_CATALYST=refuses,
                )
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertEqual(calls, [])

    def local(self, **env):
        work = self.tree()
        return self.run_script(os.path.join(work, "run_local.sh"), work, **env)

    def test_run_local_loads_a_catalyst_builds_own_modules(self):
        # As gs01's does: GS_BIN's environment is the caller's.
        for env, loaded, binary in self.cases():
            if not {"GS_BIN_CATALYST", "GS_MODULES_CATALYST"} & set(env):
                loaded = ""
            named = "GS_BIN_CATALYST" if "GS_BIN_CATALYST" in env else "GS_BIN"
            with self.subTest(env=sorted(env)):
                proc, calls = self.local(RANKS="1", **env)
                self.assertEqual(proc.returncode, 0, proc.stdout)
                # The variable, as a bad path is reported as --gs-bin's.
                self.assertIn(
                    "gray-scott: {0} ({1})".format(binary, named), proc.stdout
                )
                sims = [c for c in calls if c[0] == "SIM"]
                self.assertEqual({(c[1], c[2]) for c in sims}, {(loaded, binary)})
                verdicts = [c for c in calls if c[0] == "VERDICT"]
                self.assertEqual([c[1] for c in verdicts], [""])
        proc, calls = self.local(
            GS_BIN_CATALYST=self.catalyst, GS_MODULES_CATALYST="/no/such/file"
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("/no/such/file", proc.stdout)
        self.assertEqual(calls, [])

    def test_run_local_takes_the_modules_files_binary_when_none_is_named(self):
        proc, calls = self.local(RANKS="1", GS_MODULES_CATALYST=self.own)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        sims = {(c[1], c[2]) for c in calls if c[0] == "SIM"}
        self.assertEqual(sims, {("own,", "/another/gray-scott")})

    def test_a_job_exits_with_the_verdicts_status(self):
        for site in ("ibex", "shaheen"):
            with self.subTest(site=site):
                script = "gs03_{0}_runScript.sbat".format(site)
                proc, calls = self.run_script(
                    os.path.join(self.VIGNETTE, script),
                    self.tree(),
                    GS_BIN=self.other,
                    VERDICT_RC="1",
                )
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertTrue(calls)

    def test_run_local_passes_each_status_to_the_verdict(self):
        proc, calls = self.local(GS_BIN=self.other, RANKS="1 2", SIM_RC="7")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        verdicts = [c[3] for c in calls if c[0] == "VERDICT"]
        self.assertEqual(len(verdicts), 2)
        for argv in verdicts:
            self.assertIn("catalyst=7", argv)
            self.assertIn("export=7", argv)
        self.assertNotIn("--reference-run", verdicts[0])
        self.assertEqual(verdicts[1].count("--reference-run"), 2)

    def test_run_local_fails_when_a_verdict_does(self):
        proc, _ = self.local(GS_BIN=self.other, RANKS="1", VERDICT_RC="1")
        self.assertEqual(proc.returncode, 1, proc.stdout)


class FileLayout(unittest.TestCase):
    def test_every_test_comes_before_the_main_guard(self):
        # A class below `if __name__ == "__main__"` never runs when the file
        # is run directly (CodeRabbit on #265).
        with open(os.path.abspath(__file__)) as handle:
            text = handle.read()
        after = text.split('if __name__ == "__main__":', 1)[1]
        self.assertIsNone(re.search(r"^(class|def) ", after, re.M))


if __name__ == "__main__":
    unittest.main()
