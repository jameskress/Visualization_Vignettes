#!/usr/bin/env python3
"""The small job, build and clean-up scripts, run in temporary folders with
stand-ins for the site's commands. Needs bash, gcc and chrpath (the staging
cases are skipped without the last two), no ParaView and no Slurm.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
GS = os.path.normpath(os.path.join(HERE, "..", ".."))


class InTempDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vv-job-")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.bin = os.path.join(self.dir, "stand-ins")
        os.makedirs(self.bin)

    def write(self, name, text, executable=False):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        if executable:
            os.chmod(path, 0o755)
        return path

    def command(self, name, body):
        self.write(f"stand-ins/{name}", f"#!/bin/bash\n{body}\n", executable=True)

    def run_script(self, script, *args, cwd=None):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"])
        return subprocess.run(
            ["bash", os.path.join(GS, script), *args],
            cwd=cwd or self.dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )


class NodePlatform(InTempDir):
    SCRIPT = "sites/shaheen/2026-WOIV-scripts/node_platform.sh"

    def line(self):
        r = self.run_script(self.SCRIPT, "line")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 1)
        fields = lines[0].split()
        for field in fields:  # corpus_index.py splits at spaces, then at "="
            self.assertIn("=", field)
        return dict(field.split("=", 1) for field in fields)

    def test_the_line_has_this_machine_s_values(self):
        self.command(
            "cxi_stat",
            "printf '%s\\n' 'Device: cxi0' '    FW Version: 1.5.53' "
            "'    Link speed: BS_200G' '    Link state: up' 'Device: cxi1' "
            "'    FW Version: 9.9.9'",
        )
        got = self.line()
        self.assertEqual(
            (got["nic_fw"], got["nic_link"], got["nic_state"]),
            ("1.5.53", "BS_200G", "up"),
        )
        self.assertEqual(got["host"], os.uname().nodename)
        self.assertEqual(got["kernel"], os.uname().release)
        with open("/proc/meminfo") as f:
            total = next(ln.split()[1] for ln in f if ln.startswith("MemTotal"))
        self.assertEqual(got["mem_kB"], total)
        self.assertGreaterEqual(int(got["cpus"]), 1)
        float(got["load_1min"])

    def test_a_value_with_a_space_stays_one_field(self):
        self.command(
            "cxi_stat", "echo '    Link speed: 200 Gbps'; echo '    Link state: up'"
        )
        got = self.line()
        self.assertEqual((got["nic_link"], got["nic_fw"]), ("200_Gbps", "na"))

    def test_the_full_detail_has_every_section(self):
        r = self.run_script(self.SCRIPT, "full")
        self.assertEqual(r.returncode, 0, r.stderr)
        for section in ("uname", "os-release", "lscpu", "meminfo", "cpufreq"):
            self.assertIn(f"== {section}", r.stdout)


@unittest.skipUnless(
    shutil.which("gcc") and shutil.which("chrpath"), "needs gcc and chrpath"
)
class CatalystStage(InTempDir):
    SCRIPT = "sites/shaheen/build-catalyst-stage.sh"

    def install(self, rpath="{I}/lib"):
        """A small install whose library has this DT_RPATH; returns its path."""
        root = os.path.join(self.dir, "pv", "install")
        os.makedirs(os.path.join(root, "lib", "catalyst"))
        source = self.write("a.c", "int f(void) { return 1; }\n")
        flags = "-Wl,--disable-new-dtags,-rpath," + rpath.format(I=root)
        library = os.path.join(root, "lib", "catalyst", "liba.so")
        subprocess.run(
            ["gcc", "-shared", "-fPIC", flags, source, "-o", library], check=True
        )
        self.write("pv/install/lib/libb.a", "static")
        self.write("pv/install/lib/.debug/liba.so.debug", "debug")
        return root

    def staged_rpath(self):
        out = os.path.join(self.dir, "out")
        os.makedirs(out)
        tar = os.path.join(self.dir, "pv-lib.tar")
        subprocess.run(["tar", "-C", out, "-xf", tar], check=True)
        self.assertEqual(sorted(os.listdir(os.path.join(out, "lib"))), ["catalyst"])
        r = subprocess.run(
            ["chrpath", "-l", os.path.join(out, "lib", "catalyst", "liba.so")],
            capture_output=True,
            text=True,
            check=True,
        )
        return r.stdout.strip().split("PATH=", 1)[1]

    def test_the_library_paths_point_into_the_copy(self):
        r = self.run_script(
            self.SCRIPT, self.install("{I}/lib:{I}/lib:{I}/lib/catalyst:/usr/lib")
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            self.staged_rpath(), "$ORIGIN/..:$ORIGIN/..:$ORIGIN/../catalyst:/usr/lib"
        )
        check = ["sha256sum", "-c", "pv-lib.tar.sha256"]
        subprocess.run(check, cwd=self.dir, check=True, capture_output=True)

    def test_a_folder_whose_name_only_starts_with_lib_is_left_alone(self):
        """<install>/lib64 became $ORIGIN/..64, which is nowhere."""
        root = self.install("{I}/lib64:{I}/lib")
        r = self.run_script(self.SCRIPT, root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.staged_rpath(), f"{root}/lib64:$ORIGIN/..")

    def test_a_tarball_in_use_is_not_overwritten(self):
        root = self.install()
        tar = self.write("pv-lib.tar", "used by runs")
        self.assertNotEqual(self.run_script(self.SCRIPT, root).returncode, 0)
        with open(tar) as f:
            self.assertEqual(f.read(), "used by runs")
        self.assertFalse(os.path.exists(tar + ".lock"))


class IbexJob(InTempDir):
    SCRIPT = "sites/ibex/run-ibex.sbat"

    def setUp(self):
        super().setUp()
        self.command("mpirun", 'echo "mpirun $*"; exit ${MPI_EXIT:-0}')
        self.write("MODULES.sh", "echo modules loaded\n")

    def test_it_runs_the_installed_program_with_the_given_settings(self):
        self.write("gray-scott", "", executable=True)
        self.write("mine.json", "{}")
        r = self.run_script(self.SCRIPT, "mine.json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("modules loaded", r.stdout)
        self.assertIn("./gray-scott --settings-file=mine.json", r.stdout)

    def test_the_default_settings_file_is_one_that_is_installed(self):
        self.write("gray-scott", "", executable=True)
        name = "settings-vtk-pvti.json"
        shutil.copy(os.path.join(GS, "configs", "miniapp-settings", name), self.dir)
        r = self.run_script(self.SCRIPT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"--settings-file={name}", r.stdout)

    def test_a_missing_program_or_settings_file_fails_before_the_run(self):
        r = self.run_script(self.SCRIPT)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("mpirun", r.stdout)
        self.assertIn("gray-scott", r.stderr)

    def test_a_failed_run_fails_the_job(self):
        self.write("gray-scott", "", executable=True)
        self.write("s.json", "{}")
        self.command("mpirun", "exit 3")
        self.assertEqual(self.run_script(self.SCRIPT, "s.json").returncode, 3)


class CleanupRun(InTempDir):
    def test_it_removes_run_output_and_nothing_else(self):
        output = (
            "grayScott-0020.pvti grayScott-0020/a.vti gray_scott.bp/data.0 "
            "datasets/grid_000000.vtpd view.png everything.log "
            "latest_readable.log gs.sst writer_timers/rank_0.csv "
            "reader_timers/rank_0.csv ascent_filter_times_0.csv ascent_data.root"
        ).split()
        kept = (
            "gray-scott settings-none.json catalyst-save-data.py img/a.png "
            "perf/run/summary.json my-notes.log"
        ).split()
        for name in output + kept:
            self.write("run/" + name, "x")
        self.write("outside.png", "x")
        run = os.path.join(self.dir, "run")
        r = self.run_script("scripts/cleanupRun.sh", cwd=run)
        self.assertEqual(r.returncode, 0, r.stderr)
        left = sorted(
            os.path.relpath(os.path.join(d, f), run)
            for d, _, files in os.walk(run)
            for f in files
        )
        self.assertEqual(left, sorted(kept))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "outside.png")))


class CatalystSaveData(unittest.TestCase):
    """Only the choice of writer; stand-ins replace ParaView's modules."""

    def extractor(self, vtk_class):
        class Anything:
            def __getattr__(self, name):
                return Anything()

            def __call__(self, *args, **kwargs):
                return Anything()

        class Grid:
            def IsA(self, name):
                return name == vtk_class

            def GetClassName(self):
                return vtk_class

        class Producer(Anything):
            def GetClientSideObject(self):
                return types.SimpleNamespace(GetOutputDataObject=lambda port: Grid())

            def GetPointDataInformation(self):
                return types.SimpleNamespace(GetNumberOfArrays=lambda: 0)

        made = []
        paraview = types.ModuleType("paraview")
        catalyst = types.ModuleType("paraview.catalyst")
        simple = types.ModuleType("paraview.simple")
        paraview.catalyst, paraview.simple = catalyst, simple
        catalyst.Options = Anything
        catalyst.get_args = lambda: ["--channel-name=grid"]
        catalyst.get_execute_params = list
        simple.TrivialProducer = lambda registrationName: Producer()
        simple.CreateExtractor = lambda kind, *a, **k: made.append(kind)
        modules = {
            "paraview": paraview,
            "paraview.catalyst": catalyst,
            "paraview.simple": simple,
        }
        path = os.path.join(GS, "configs/catalyst_scripts/catalyst-save-data.py")
        with open(path) as f, unittest.mock.patch.dict(sys.modules, modules):
            exec(compile(f.read(), path, "exec"), {"__name__": "pipeline"})
        return made

    def test_the_writer_fits_the_data(self):
        self.assertEqual(self.extractor("vtkImageData"), ["VTI"])
        self.assertEqual(self.extractor("vtkPartitionedDataSet"), ["VTPD"])

    def test_unknown_data_is_named_with_its_channel(self):
        with self.assertRaisesRegex(RuntimeError, "vtkTable.*grid"):
            self.extractor("vtkTable")


if __name__ == "__main__":
    unittest.main()
