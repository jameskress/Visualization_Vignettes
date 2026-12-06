#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_windows_port.py -- the harness's Windows paths, checked on Linux
#
#   python3 -m unittest -v Testing/test_windows_port.py
#
# render-01 (a Windows 11 workstation, 30 Nov 2026) runs the suite natively.
# The Windows code sits behind sys.platform checks so the Linux paths do not
# change; these tests fake the platform, the registry and the Energy Meter
# counters so CI (Linux) keeps the Windows paths honest, and they pin that
# the Linux answers are what they were.
#
# Standard library only, plus the suite's own modules.
#
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import metrics  # noqa: E402
import node_telemetry  # noqa: E402
import prepare_machine  # noqa: E402
import run_tests  # noqa: E402
import test_suite  # noqa: E402
import verify  # noqa: E402


class ExecutableLookup(unittest.TestCase):
    def test_the_variable_directory_finds_name_exe_on_windows(self):
        with tempfile.TemporaryDirectory() as root:
            exe = os.path.join(root, "pvbatch.exe")
            open(exe, "w").close()
            os.chmod(exe, 0o755)
            for find in (run_tests.find_executable, prepare_machine.find_executable):
                with mock.patch.dict(os.environ, {"PARAVIEW_PATH": root}):
                    with mock.patch.object(sys, "platform", "win32"):
                        self.assertEqual(find("pvbatch", "PARAVIEW_PATH"), exe)
                    # Linux never looks for name.exe.
                    with mock.patch.object(sys, "platform", "linux"):
                        with mock.patch("shutil.which", return_value=None):
                            self.assertIsNone(find("pvbatch", "PARAVIEW_PATH"))

    def test_mpiexec_is_a_launcher_choice(self):
        self.assertIn(
            "mpiexec",
            run_tests.build_parser()._option_string_actions["--launcher"].choices,
        )


class MpiexecCommand(unittest.TestCase):
    def args(self, ranks):
        return types.SimpleNamespace(
            offscreen=True, launcher="mpiexec", ranks=ranks, nodes=1, threads=1
        )

    def test_ms_mpi_command(self):
        def find(name, var):
            return {
                "pvbatch": "C:/PV/bin/pvbatch.exe",
                "mpiexec": "C:/MSMPI/mpiexec.exe",
            }[name]

        with mock.patch.object(run_tests, "find_executable", side_effect=find):
            cmd, err = run_tests.build_paraview_command("ex.py", ["--x"], self.args(4))
            self.assertIsNone(err)
            self.assertEqual(
                cmd,
                [
                    "C:/MSMPI/mpiexec.exe",
                    "-n",
                    "4",
                    "C:/PV/bin/pvbatch.exe",
                    "--force-offscreen-rendering",
                    "ex.py",
                    "--x",
                ],
            )
            # One rank runs pvbatch directly, as with mpirun.
            cmd, err = run_tests.build_paraview_command("ex.py", [], self.args(1))
            self.assertEqual(cmd[0], "C:/PV/bin/pvbatch.exe")


class LoadAverage(unittest.TestCase):
    def test_none_where_there_is_no_load_average(self):
        with mock.patch.object(
            os, "getloadavg", side_effect=AttributeError, create=True
        ):
            self.assertIsNone(run_tests.load_average())

    def test_rounded_on_linux(self):
        with mock.patch.object(
            os, "getloadavg", return_value=(1.234, 0, 0), create=True
        ):
            self.assertEqual(run_tests.load_average(), 1.23)


class MetricsWithoutResource(unittest.TestCase):
    def test_no_getrusage_gives_no_fallback_figures(self):
        with mock.patch.object(metrics, "resource", None):
            self.assertEqual(metrics.child_rusage_snapshot(), {})
            out = metrics.gather_metrics(
                "ex01_pvScreenshot", 0.0, 2.0, run_result={"succeeded": True}, before={}
            )
        self.assertEqual(out["cpu_measurement_scope"], "unavailable-no-tree-sample")
        self.assertEqual(out["memory_measurement_scope"], "unavailable-no-tree-sample")
        self.assertNotIn("cpu_seconds", out)

    def test_windows_memory_and_io_have_their_own_scopes(self):
        sample = {
            "succeeded": True,
            "peak_rss_mb": 317.4,
            "tree_cpu_seconds": 3.5,
            "io_read_bytes": 6 * 2**20,
            "io_write_bytes": 0,
            "io_rchar_bytes": 0,
            "io_wchar_bytes": 0,
        }
        with mock.patch.object(metrics, "resource", None), mock.patch.object(
            sys, "platform", "win32"
        ):
            out = metrics.gather_metrics(
                "ex01_pvScreenshot", 0.0, 2.0, run_result=sample, before={}
            )
        self.assertEqual(out["memory_measurement_scope"], metrics.WINDOWS_WS_SCOPE)
        self.assertEqual(out["cpu_measurement_scope"], "child-tree-sampled")
        self.assertEqual(out.get("io_scope"), metrics.WINDOWS_IO_SCOPE)
        # Linux keeps its names.
        out = metrics.gather_metrics(
            "ex01_pvScreenshot", 0.0, 2.0, run_result=sample, before={}
        )
        self.assertEqual(out["memory_measurement_scope"], "child-tree-sampled")
        self.assertEqual(out.get("io_scope"), metrics.IO_TREE_SCOPE)


class FakeMeter(object):
    def __init__(self, values):
        self.values = values

    def paths(self):
        return list(self.values)

    def read_pwh(self, path):
        return self.values.get(path)


class EnergyMeter(unittest.TestCase):
    PATHS = {
        "\\\\render-01\\Energy Meter(rapl_package0_pkg)\\Energy": 1960688565601666,
        "\\\\render-01\\Energy Meter(rapl_package0_dram)\\Energy": 704624511940555,
        "\\\\render-01\\Energy Meter(rapl_package0_pp0)\\Energy": 0,
        "\\\\render-01\\Energy Meter(_total)\\Energy": 1,
    }

    def test_package_and_dram_zones_only(self):
        zones = node_telemetry.windows_energy_zones(FakeMeter(self.PATHS))
        kinds = sorted(kind for kind, _ in zones.values())
        self.assertEqual(kinds, ["dram", "package"])
        self.assertTrue(
            all(z.startswith(node_telemetry.WINDOWS_ZONE_PREFIX) for z in zones)
        )

    def test_picowatt_hours_become_microjoules(self):
        # Measured on render-01: 1.392e11 pWh in 11.1 s at 47 W = 501 J.
        path = "\\\\render-01\\Energy Meter(rapl_package0_pkg)\\Energy"
        meter = FakeMeter({path: 139242480278})
        with mock.patch.object(node_telemetry, "_windows_meter", return_value=meter):
            uj = node_telemetry.read_uj(node_telemetry.WINDOWS_ZONE_PREFIX + path)
        self.assertAlmostEqual(uj / 1e6, 501.27, places=1)

    def test_linux_reads_files_as_before(self):
        with tempfile.NamedTemporaryFile("w", suffix="energy_uj", delete=False) as f:
            f.write("123456\n")
        try:
            self.assertEqual(node_telemetry.read_uj(f.name), 123456)
        finally:
            os.unlink(f.name)
        with mock.patch.object(sys, "platform", "linux"):
            self.assertIsNone(node_telemetry._windows_meter())

    def test_only_valid_or_new_pdh_data_counts(self):
        """The real read_pwh against a fake PDH: valid (0) and new (1) data
        are kept, anything else is None (CodeRabbit on #213)."""
        import ctypes

        class FakePdh(object):
            def __init__(self, status, value):
                self.status, self.value = status, value

            def PdhCollectQueryData(self, query):
                return 0

            def PdhGetRawCounterValue(self, handle, kind, raw):
                raw._obj.CStatus = self.status
                raw._obj.FirstValue = self.value
                return 0

        meter = object.__new__(node_telemetry._WindowsEnergyMeter)
        meter._ct = ctypes
        meter._query = None
        meter._counters = {"p": object()}
        for status, expected in ((0, 1234), (1, 1234), (0xC0000BBA, None), (3, None)):
            meter._pdh = FakePdh(status, 1234)
            self.assertEqual(meter.read_pwh("p"), expected, hex(status))
        meter._pdh = FakePdh(0, -5)
        self.assertIsNone(meter.read_pwh("p"))
        self.assertIsNone(meter.read_pwh("missing"))

    def test_the_source_is_named(self):
        meter = FakeMeter(self.PATHS)
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(
            node_telemetry, "_windows_meter", return_value=meter
        ):
            zones, source = node_telemetry.cpu_energy_zones()
        self.assertEqual(source, "windows_energy_meter")
        self.assertEqual(len(zones), 2)


class WindowsMachineInfo(unittest.TestCase):
    def test_windows_11_from_the_build_number(self):
        reg = {
            "ProductName": "Windows 10 Pro",
            "EditionID": "Professional",
            "CurrentBuild": "26300",
            "UBR": 10075,
        }
        with mock.patch.object(test_suite, "_windows_registry", return_value=reg):
            self.assertEqual(
                test_suite.windows_release(), "Windows 11 Pro (build 26300.10075)"
            )
        reg["CurrentBuild"] = "19045"
        with mock.patch.object(test_suite, "_windows_registry", return_value=reg):
            self.assertEqual(
                test_suite.windows_release(), "Windows 10 Pro (build 19045.10075)"
            )
        with mock.patch.object(test_suite, "_windows_registry", return_value={}):
            self.assertIsNone(test_suite.windows_release())

    def test_cpu_model_spaces_collapsed(self):
        cpu = {"ProcessorNameString": "Intel(R) Xeon(R) Gold 6150 CPU @ 2.70GHz   "}
        with mock.patch.object(test_suite, "_windows_registry", return_value=cpu):
            info = test_suite.windows_hardware()
        self.assertEqual(info["cpu_model"], "Intel(R) Xeon(R) Gold 6150 CPU @ 2.70GHz")
        self.assertIn("memory_total_gb", info)

    def test_run_tests_uses_this_interpreter_on_windows(self):
        args = types.SimpleNamespace(
            test_type="ParaView",
            machine="local",
            nodes=1,
            ranks=1,
            partition="batch",
            walltime="00:20:00",
            threads=1,
            launcher="auto",
            offscreen=True,
            timeout=600,
            write_metrics=True,
            vignette_arg=[],
            account=None,
            data_dir=None,
            image_height=None,
            image_width=None,
            timesteps=None,
            verbose=False,
        )
        with mock.patch.object(sys, "platform", "win32"), mock.patch(
            "shutil.which", return_value="C:/Python312/python.exe"
        ):
            cmd = test_suite.build_run_command("ex01", args)[0]
        self.assertEqual(cmd[0], sys.executable)
        # Linux keeps taking python from PATH.
        with mock.patch.object(sys, "platform", "linux"), mock.patch(
            "shutil.which", return_value="/usr/bin/python"
        ):
            cmd = test_suite.build_run_command("ex01", args)[0]
        self.assertEqual(cmd[0], "/usr/bin/python")


class ResultsOfAnotherShape(unittest.TestCase):
    def test_a_list_is_reported_not_a_crash(self):
        # render-01, 30 Nov 2026: a results file that was a list crashed the
        # whole VisIt suite in compare_results_json.
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out.json")
            base = os.path.join(d, "base.json")
            with open(out, "w") as f:
                f.write("[]")
            with open(base, "w") as f:
                f.write('{"metrics": {}}')
            result = verify.compare_results_json(base, out)
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("list", result["detail"])


class SummaryOfVignettesThatDidNotRun(unittest.TestCase):
    """render-01, 30 Nov 2026: the VisIt suite crashed at ex06 and the
    summary still reported ex07 to ex12, which never ran, as passing."""

    def test_no_run_result_is_not_run_not_pass(self):
        import contextlib
        import io
        import json

        with tempfile.TemporaryDirectory() as suite:
            os.makedirs(os.path.join(suite, "ex01_demo", "Testing"))
            os.makedirs(os.path.join(suite, "ex02_demo", "Testing"))
            with open(
                os.path.join(
                    suite, "ex01_demo", "Testing", run_tests.RUN_RESULT_FILENAME
                ),
                "w",
            ) as f:
                json.dump({"succeeded": True, "returncode": 0}, f)
            written = os.path.join(HERE, "ParaView_unit-test-box_summary_report.json")
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    report = test_suite.create_summary_report(
                        suite,
                        "ParaView",
                        "unit-test-box",
                        False,
                        check_performance=False,
                    )
            finally:
                if os.path.exists(written):
                    os.remove(written)
        ran, missed = (
            report["test_results"]["ex01_demo"],
            report["test_results"]["ex02_demo"],
        )
        self.assertTrue(ran["run_succeeded"])
        self.assertFalse(missed["run_succeeded"])
        self.assertTrue(missed["skipped"])
        self.assertIn("not run", missed["skip_reason"])
        self.assertFalse(report["any_tests_failed"])

    def test_a_selected_vignette_without_a_result_failed_to_run(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as suite:
            testing = os.path.join(suite, "ex02_demo", "Testing")
            os.makedirs(testing)
            written = os.path.join(HERE, "ParaView_unit-test-box_summary_report.json")
            with mock.patch.object(
                test_suite, "SELECTED_THIS_RUN", {os.path.realpath(testing)}
            ):
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        report = test_suite.create_summary_report(
                            suite,
                            "ParaView",
                            "unit-test-box",
                            False,
                            check_performance=False,
                        )
                finally:
                    if os.path.exists(written):
                        os.remove(written)
        self.assertTrue(report["any_tests_failed"])
        self.assertIn("ex02_demo", [list(f)[0] for f in report["failed_runs"]])
        self.assertNotIn("skipped", report["test_results"]["ex02_demo"])

    def test_an_older_result_of_an_unselected_vignette_is_not_reported(self):
        # A --test_number run after a full run: the vignettes it did not
        # select still hold the earlier run's run_result.json, and the
        # summary reported that older verdict as this run's.
        import contextlib
        import io
        import json

        with tempfile.TemporaryDirectory() as suite:
            ran = os.path.join(suite, "ex01_demo", "Testing")
            old = os.path.join(suite, "ex02_demo", "Testing")
            for testing, ok in ((ran, True), (old, False)):
                os.makedirs(testing)
                with open(
                    os.path.join(testing, run_tests.RUN_RESULT_FILENAME), "w"
                ) as f:
                    json.dump({"succeeded": ok, "returncode": 0 if ok else 1}, f)
            written = os.path.join(HERE, "ParaView_unit-test-box_summary_report.json")

            def summary(selected, local_run=True):
                with mock.patch.object(
                    test_suite, "SELECTED_THIS_RUN", selected
                ), mock.patch.object(test_suite, "LOCAL_RUN", local_run):
                    try:
                        with contextlib.redirect_stdout(io.StringIO()):
                            return test_suite.create_summary_report(
                                suite,
                                "ParaView",
                                "unit-test-box",
                                False,
                                check_performance=False,
                            )
                    finally:
                        if os.path.exists(written):
                            os.remove(written)

            report = summary({os.path.realpath(ran)})
            stale = report["test_results"]["ex02_demo"]
            self.assertTrue(stale["skipped"])
            self.assertIn("not selected", stale["skip_reason"])
            self.assertFalse(report["any_tests_failed"])
            self.assertNotIn("ex02_demo", [list(f)[0] for f in report["failed_runs"]])
            self.assertTrue(report["test_results"]["ex01_demo"]["run_succeeded"])
            # A local run that selected nothing (--test_number out of range)
            # reports no older verdict either.
            report = summary(set())
            self.assertTrue(report["test_results"]["ex01_demo"]["skipped"])
            self.assertFalse(report["any_tests_failed"])
            # --generate-metrics and --submit read the results on disk.
            report = summary(set(), local_run=False)
            self.assertTrue(report["test_results"]["ex01_demo"]["run_succeeded"])
            self.assertTrue(report["any_tests_failed"])  # ex02's older failure

    def test_a_missing_result_fails_the_exit_status_too(self):
        with tempfile.TemporaryDirectory() as testing:
            with mock.patch.object(
                test_suite, "SELECTED_THIS_RUN", {os.path.realpath(testing)}
            ), mock.patch("sys.stdout"):
                self.assertTrue(test_suite.check_failure(testing, False))
                # Even where a GPU exemption would apply.
                with mock.patch.object(
                    test_suite, "is_gpu_test_allowed_to_fail", return_value=True
                ):
                    self.assertTrue(test_suite.check_failure(testing, True))
            # Not selected (a --test_number or --submit run): not a failure.
            with mock.patch.object(test_suite, "SELECTED_THIS_RUN", set()):
                self.assertFalse(test_suite.check_failure(testing, False))

    def test_the_recorded_verdict_follows_the_same_rule(self):
        # CodeRabbit on #213: the history's verdict must not record a pass
        # for a selected GPU-exempt vignette that left no result.
        with tempfile.TemporaryDirectory() as testing:
            with mock.patch.object(
                test_suite, "is_gpu_test_allowed_to_fail", return_value=True
            ):
                with mock.patch.object(
                    test_suite, "SELECTED_THIS_RUN", {os.path.realpath(testing)}
                ):
                    self.assertFalse(test_suite.gpu_exemption_applies(testing, True))
                    open(
                        os.path.join(testing, run_tests.RUN_RESULT_FILENAME), "w"
                    ).write('{"succeeded": false}')
                    self.assertTrue(test_suite.gpu_exemption_applies(testing, True))
                self.assertFalse(test_suite.gpu_exemption_applies(testing, False))
        source = open(os.path.join(HERE, "test_suite.py")).read()
        self.assertIn("gpu_exempt=gpu_exemption_applies(", source)

    def test_submitted_jobs_are_not_selected_local_runs(self):
        source = open(os.path.join(HERE, "test_suite.py")).read()
        self.assertIn("    if not args.submit:\n        SELECTED_THIS_RUN.add(", source)

    def test_a_results_list_declares_nothing(self):
        with tempfile.TemporaryDirectory() as suite:
            vignette = os.path.join(suite, "ex06_demo")
            os.makedirs(os.path.join(vignette, "Testing"))
            with open(
                os.path.join(vignette, "Testing", "ex06_demo_results.json"), "w"
            ) as f:
                f.write("[]")
            self.assertEqual(test_suite.declared_numeric_extracts(vignette), [])
            self.assertIsNone(test_suite.declared_image_tolerance(vignette))


class WindowsKeyPrompt(unittest.TestCase):
    def test_the_harness_answers_input_on_windows_only(self):
        source = open(os.path.join(HERE, "run_tests.py")).read()
        self.assertIn("stdin=subprocess.PIPE if windows else None", source)
        # The prompt it answers is still in the VisIt vignettes.
        root = os.path.dirname(HERE)
        script = os.path.join(
            root, "VisIt_Vignettes", "ex00_visitQuery", "ex00_visitQuery.py"
        )
        self.assertIn('input("Press any key to close")', open(script).read())


if __name__ == "__main__":
    unittest.main()
