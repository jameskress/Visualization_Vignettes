#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_storage_probe.py -- the file-system probe taken before each vignette
#
#   python3 -m unittest -v Testing/test_storage_probe.py
#
# 30 Nov 2026: the recorded run on Shaheen and Ibex was 5 to 15 s slower per
# vignette for reasons outside the harness, and nothing in the record said
# so. The probe records how fast the file system answered; these tests pin
# that it measures, flags a slow file system, never stops a vignette, does
# not change execution_time, and that the summary keeps every slow pass and
# says when a probe took no measurement.
#
# Standard library only, plus the suite's own modules.
#
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import metrics  # noqa: E402
import run_tests  # noqa: E402
import storage_probe  # noqa: E402
import test_suite  # noqa: E402

# Limits far above any real disk, so a test cannot depend on the host's speed.
HIGH = {key: 1e9 for key in storage_probe.SLOW_MS}


class Probe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.out = os.path.join(self.tmp.name, "out")
        os.makedirs(self.data)
        os.makedirs(self.out)
        with open(os.path.join(self.data, storage_probe.PROBE_FILE), "wb") as f:
            f.write(b"\1" * (5 * 2**20))

    def tearDown(self):
        self.tmp.cleanup()

    def test_measures_and_cleans_up(self):
        with mock.patch.dict(storage_probe.SLOW_MS, HIGH):
            fields = storage_probe.probe(self.data, self.out)
        for key in storage_probe.SLOW_MS:
            self.assertIsInstance(fields[key], float, key)
        self.assertTrue(storage_probe.measured(fields))
        self.assertIn("MiB", fields["storage_probe_scope"])
        self.assertGreater(fields["storage_probe_s"], 0)
        self.assertNotIn("storage_probe_slow", fields)
        self.assertNotIn("storage_probe_error", fields)
        self.assertEqual(os.listdir(self.out), [])

    def test_a_slow_file_system_is_flagged(self):
        limits = dict(HIGH, storage_probe_write_ms=-1.0)
        with mock.patch.dict(storage_probe.SLOW_MS, limits):
            fields = storage_probe.probe(self.data, self.out)
        self.assertEqual(fields["storage_probe_slow"], ["storage_probe_write_ms"])
        self.assertIn("SLOW", storage_probe.describe(fields))

    def test_no_data_or_a_failure_is_reported_not_raised(self):
        for data, out in (
            (os.path.join(self.tmp.name, "none"), self.out),
            (self.data, os.path.join(self.tmp.name, "none")),
        ):
            fields = storage_probe.probe(data, out)
            self.assertIn("storage_probe_error", fields)
            self.assertIn("storage_probe_s", fields)
            self.assertFalse(storage_probe.measured(fields))
        self.assertEqual(storage_probe.probe(None, self.out), {})
        self.assertIn("not run", storage_probe.describe({}))

    def test_the_first_lookup_is_timed(self):
        # A slow stat() before the timers was neither measured nor taken off
        # the vignette's time (CodeRabbit on #219).
        real = os.path.isfile

        def slow_isfile(path):
            time.sleep(0.2)
            return real(path)

        with mock.patch.dict(
            storage_probe.SLOW_MS, dict(HIGH, storage_probe_meta_ms=100.0)
        ):
            with mock.patch("os.path.isfile", side_effect=slow_isfile):
                fields = storage_probe.probe(self.data, self.out)
        self.assertGreaterEqual(fields["storage_probe_meta_ms"], 200.0)
        self.assertEqual(fields["storage_probe_slow"], ["storage_probe_meta_ms"])
        self.assertGreaterEqual(fields["storage_probe_s"], 0.2)

    def test_an_error_does_not_name_the_path(self):
        # The record is published, and check_submission refuses one with a
        # path in it (#269).
        found = [storage_probe.probe(os.path.join(self.data, "none"), self.out)]
        for where in ("os.fsync", "storage_probe._probe_software"):
            for error in (
                OSError(13, "Permission denied", self.data),
                OSError(self.data),
            ):
                with mock.patch(where, side_effect=error):
                    found.append(
                        storage_probe.probe(self.data, self.out, software=self.data)
                    )
        for fields in found:
            self.assertTrue(fields["storage_probe_error"])
            self.assertNotIn(os.path.dirname(self.data), fields["storage_probe_error"])

    def test_a_failed_step_still_reports_its_time(self):
        def slow_failing_fsync(fd):
            time.sleep(0.2)
            raise OSError("fsync failed")

        with mock.patch.dict(storage_probe.SLOW_MS, HIGH):
            with mock.patch("os.fsync", side_effect=slow_failing_fsync):
                fields = storage_probe.probe(self.data, self.out)
        self.assertGreaterEqual(fields["storage_probe_s"], 0.2)
        self.assertIn("fsync failed", fields["storage_probe_error"])
        self.assertIn("storage_probe_read_ms", fields)
        self.assertNotIn("storage_probe_write_ms", fields)
        self.assertEqual(os.listdir(self.out), [])


class SoftwareTree(unittest.TestCase):
    """1 Dec 2026: the slowdown came from /sw/vis2, where ParaView and VisIt
    load from, not from /scratch; the probe times that tree too."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.data = os.path.join(root, "data")
        self.out = os.path.join(root, "out")
        self.install = os.path.join(root, "pv", "install")
        for d in (
            self.data,
            self.out,
            os.path.join(self.install, "bin"),
            os.path.join(self.install, "lib"),
        ):
            os.makedirs(d)
        with open(os.path.join(self.data, storage_probe.PROBE_FILE), "wb") as f:
            f.write(b"\1" * (5 * 2**20))
        self.pvbatch = os.path.join(self.install, "bin", "pvbatch")
        open(self.pvbatch, "w").write("#!/bin/sh\n")
        with open(os.path.join(self.install, "lib", "libvtkBig.so"), "wb") as f:
            f.write(b"\2" * (5 * 2**20))
        open(os.path.join(self.install, "lib", "small.py"), "w").write("x = 1\n")
        # The cluster suites' wrapper on PATH, which execs the real binary.
        self.wrapper = os.path.join(root, "pvbin", "pvbatch")
        os.makedirs(os.path.dirname(self.wrapper))
        with open(self.wrapper, "w") as f:
            f.write('export PYTHONPATH=/x\nexec {0} "$@"\n'.format(self.pvbatch))

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_install_is_found_directly_and_through_the_wrapper(self):
        self.assertEqual(
            storage_probe.software_root([self.pvbatch, "x.py"]), self.install
        )
        self.assertEqual(
            storage_probe.software_root(
                ["srun", "-n1", self.wrapper, "--force", "x.py"]
            ),
            self.install,
        )
        self.assertIsNone(storage_probe.software_root(["python3", "x.py"]))

    def test_visit_and_windows_layouts(self):
        visit = os.path.join(self.tmp.name, "visit")
        os.makedirs(os.path.join(visit, "bin"))
        os.makedirs(os.path.join(visit, "3.5.0", "linux-x86_64", "lib"))
        open(os.path.join(visit, "bin", "visit"), "w").write("#!/bin/sh\n")
        self.assertEqual(
            storage_probe.software_root([os.path.join(visit, "bin", "visit"), "-cli"]),
            os.path.join(visit, "3.5.0", "linux-x86_64"),
        )
        win = os.path.join(self.tmp.name, "VisIt3.5.0")
        os.makedirs(os.path.join(win, "lib"))
        open(os.path.join(win, "visit.exe"), "w").write("")
        self.assertEqual(
            storage_probe.software_root([os.path.join(win, "visit.exe")]), win
        )

    def test_software_figures_are_recorded_and_flagged(self):
        software_limits = {
            "storage_probe_sw_meta_ms": -1.0,
            "storage_probe_sw_read_ms": 1e9,
        }
        with mock.patch.dict(storage_probe.SLOW_MS, HIGH), mock.patch.dict(
            storage_probe.SW_SLOW_MS, software_limits
        ):
            fields = storage_probe.probe(self.data, self.out, self.install)
        self.assertIn("storage_probe_sw_meta_ms", fields)
        self.assertIn("storage_probe_sw_read_ms", fields)
        self.assertEqual(fields["storage_probe_slow"], ["storage_probe_sw_meta_ms"])
        self.assertIn("software tree", storage_probe.describe(fields))

    def test_no_install_leaves_the_run_probed(self):
        with mock.patch.dict(storage_probe.SLOW_MS, HIGH):
            fields = storage_probe.probe(self.data, self.out, None)
        self.assertTrue(storage_probe.measured(fields))
        self.assertNotIn("storage_probe_sw_meta_ms", fields)


class SoftwareTreeReview(SoftwareTree):
    """CodeRabbit on #219 (second round)."""

    def test_discovery_is_inside_the_probe_time_but_in_neither_figure(self):
        real = storage_probe.software_root

        def slow_root(cmd):
            time.sleep(0.2)
            return real(cmd)

        with mock.patch.dict(storage_probe.SLOW_MS, HIGH), mock.patch.object(
            storage_probe, "software_root", side_effect=slow_root
        ):
            fields = storage_probe.probe(
                self.data, self.out, cmd=[self.pvbatch, "x.py"]
            )
        self.assertGreaterEqual(fields["storage_probe_s"], 0.2)
        self.assertLess(fields["storage_probe_sw_meta_ms"], 200.0)
        self.assertIn("storage_probe_sw_read_ms", fields)

    def test_a_slow_open_counts_as_software_metadata(self):
        real = os.open

        def slow_open(path, flags, *rest):
            if path.endswith("libvtkBig.so"):
                time.sleep(0.2)
            return real(path, flags, *rest)

        with mock.patch.dict(storage_probe.SLOW_MS, HIGH), mock.patch(
            "os.open", side_effect=slow_open
        ):
            fields = storage_probe.probe(self.data, self.out, self.install)
        self.assertGreaterEqual(fields["storage_probe_sw_meta_ms"], 200.0)

    def test_a_failed_software_step_is_incomplete_and_said(self):
        with mock.patch.dict(storage_probe.SLOW_MS, HIGH), mock.patch(
            "os.scandir", side_effect=OSError("stale NFS handle")
        ):
            fields = storage_probe.probe(self.data, self.out, self.install)
        self.assertFalse(storage_probe.measured(fields))
        self.assertIn("stale NFS handle", fields["storage_probe_error"])
        line = storage_probe.describe(fields)
        self.assertIn("metadata", line)
        self.assertIn("incomplete: software tree", line)


class Record(unittest.TestCase):
    def test_fields_reach_the_record_and_time_is_not_charged(self):
        run_result = {
            "succeeded": True,
            "storage_probe_s": 0.5,
            "storage_probe_meta_ms": 240.0,
            "storage_probe_read_ms": 20.0,
            "storage_probe_write_ms": 750.0,
            "storage_probe_scope": "data-4MiB-uncached-write-64KiB-fsync",
            "storage_probe_slow": ["storage_probe_meta_ms", "storage_probe_write_ms"],
        }
        out = metrics.gather_metrics(
            "ex00_pvQuery", 0.0, 3.0, run_result=run_result, before={}
        )
        self.assertAlmostEqual(out["execution_time"], 2.5)
        self.assertEqual(out["storage_probe_meta_ms"], 240.0)
        self.assertEqual(
            out["storage_probe_slow"],
            ["storage_probe_meta_ms", "storage_probe_write_ms"],
        )

    def test_a_failed_probe_is_still_subtracted(self):
        run_result = {
            "succeeded": True,
            "storage_probe_s": 5.0,
            "storage_probe_error": "OSError: fsync failed",
        }
        out = metrics.gather_metrics(
            "ex00_pvQuery", 0.0, 7.0, run_result=run_result, before={}
        )
        self.assertAlmostEqual(out["execution_time"], 2.0)
        self.assertEqual(out["storage_probe_error"], "OSError: fsync failed")


def summary(suite, seen=None):
    """create_summary_report over `suite`, with SLOW_STORAGE_SEEN = seen."""
    written = os.path.join(HERE, "ParaView_unit-test-probe_summary_report.json")
    out = io.StringIO()
    try:
        with mock.patch.object(test_suite, "SLOW_STORAGE_SEEN", seen or {}):
            with contextlib.redirect_stdout(out):
                report = test_suite.create_summary_report(
                    suite, "ParaView", "unit-test-probe", False, check_performance=False
                )
    finally:
        if os.path.exists(written):
            os.remove(written)
    return report, out.getvalue()


def write_result(testing, payload):
    os.makedirs(testing, exist_ok=True)
    with open(os.path.join(testing, run_tests.RUN_RESULT_FILENAME), "w") as f:
        json.dump(payload, f)


FAST = {
    "succeeded": True,
    "storage_probe_meta_ms": 1.0,
    "storage_probe_read_ms": 4.0,
    "storage_probe_write_ms": 1.0,
}


class Summary(unittest.TestCase):
    def test_slow_vignettes_are_listed(self):
        with tempfile.TemporaryDirectory() as suite:
            slow = dict(
                FAST,
                storage_probe_meta_ms=240.0,
                storage_probe_slow=["storage_probe_meta_ms"],
            )
            write_result(os.path.join(suite, "ex00_demo", "Testing"), slow)
            report, printed = summary(suite)
        self.assertEqual(list(report["slow_storage"][0]), ["ex00_demo"])
        self.assertIn("SLOW STORAGE before 1 vignette(s): ex00_demo", printed)
        self.assertEqual(report["storage_probe_unavailable"], [])

    def test_a_slow_earlier_pass_is_kept(self):
        # Under --repeat only the last pass's result survives; a slow first
        # pass must still be reported (CodeRabbit on #219).
        with tempfile.TemporaryDirectory() as suite:
            testing = os.path.join(suite, "ex00_demo", "Testing")
            write_result(testing, FAST)
            seen = {os.path.realpath(testing): {"storage_probe_meta_ms": 240.0}}
            report, _ = summary(suite, seen)
        self.assertEqual(
            report["slow_storage"], [{"ex00_demo": {"storage_probe_meta_ms": 240.0}}]
        )

    def test_an_unprobed_vignette_is_not_called_clean(self):
        with tempfile.TemporaryDirectory() as suite:
            write_result(
                os.path.join(suite, "ex00_demo", "Testing"),
                {"succeeded": True, "storage_probe_error": "no noise.silo"},
            )
            write_result(os.path.join(suite, "ex01_demo", "Testing"), FAST)
            report, _ = summary(suite)
        self.assertEqual(report["storage_probe_unavailable"], ["ex00_demo"])
        self.assertEqual(report["slow_storage"], [])


class UnprobedAcrossPasses(unittest.TestCase):
    def test_an_unprobed_earlier_pass_is_kept(self):
        # A pass whose probe failed, then a complete fast one: the summary
        # must still count the vignette as not fully probed (CodeRabbit #219).
        with tempfile.TemporaryDirectory() as suite:
            testing = os.path.join(suite, "ex00_demo", "Testing")
            write_result(testing, FAST)
            with mock.patch.object(
                test_suite, "UNPROBED_SEEN", {os.path.realpath(testing)}
            ):
                report, _ = summary(suite)
        self.assertEqual(report["storage_probe_unavailable"], ["ex00_demo"])

    def test_all_fast_passes_stay_clear(self):
        with tempfile.TemporaryDirectory() as suite:
            write_result(os.path.join(suite, "ex00_demo", "Testing"), FAST)
            with mock.patch.object(test_suite, "UNPROBED_SEEN", set()):
                report, _ = summary(suite)
        self.assertEqual(report["storage_probe_unavailable"], [])


if __name__ == "__main__":
    unittest.main()
