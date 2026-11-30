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
# that it measures, flags a slow file system, never stops a vignette, and
# does not change execution_time.
#
# Standard library only, plus the suite's own modules.
#
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import metrics  # noqa: E402
import storage_probe  # noqa: E402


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
        fields = storage_probe.probe(self.data, self.out)
        for key in storage_probe.SLOW_MS:
            self.assertIsInstance(fields[key], float, key)
        self.assertIn("MiB", fields["storage_probe_scope"])
        self.assertGreater(fields["storage_probe_s"], 0)
        self.assertNotIn("storage_probe_slow", fields)
        self.assertEqual(os.listdir(self.out), [])

    def test_a_slow_file_system_is_flagged(self):
        with mock.patch.dict(storage_probe.SLOW_MS, {"storage_probe_write_ms": -1.0}):
            fields = storage_probe.probe(self.data, self.out)
        self.assertEqual(fields["storage_probe_slow"], ["storage_probe_write_ms"])
        self.assertIn("SLOW", storage_probe.describe(fields))

    def test_no_data_or_a_failure_is_empty_not_an_error(self):
        self.assertEqual(
            storage_probe.probe(os.path.join(self.tmp.name, "none"), self.out), {}
        )
        self.assertEqual(
            storage_probe.probe(self.data, os.path.join(self.tmp.name, "none")), {}
        )
        with mock.patch("os.open", side_effect=OSError("gone")):
            self.assertEqual(storage_probe.probe(self.data, self.out), {})
        self.assertEqual(storage_probe.describe({}), "storage probe: not run")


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


class Summary(unittest.TestCase):
    def test_slow_vignettes_are_listed(self):
        import contextlib
        import io
        import json

        import run_tests
        import test_suite

        with tempfile.TemporaryDirectory() as suite:
            testing = os.path.join(suite, "ex00_demo", "Testing")
            os.makedirs(testing)
            with open(os.path.join(testing, run_tests.RUN_RESULT_FILENAME), "w") as f:
                json.dump(
                    {
                        "succeeded": True,
                        "storage_probe_meta_ms": 240.0,
                        "storage_probe_slow": ["storage_probe_meta_ms"],
                    },
                    f,
                )
            written = os.path.join(HERE, "ParaView_unit-test-probe_summary_report.json")
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    report = test_suite.create_summary_report(
                        suite,
                        "ParaView",
                        "unit-test-probe",
                        False,
                        check_performance=False,
                    )
            finally:
                if os.path.exists(written):
                    os.remove(written)
        self.assertEqual(list(report["slow_storage"][0]), ["ex00_demo"])
        self.assertIn("SLOW STORAGE before 1 vignette(s): ex00_demo", out.getvalue())


if __name__ == "__main__":
    unittest.main()
