#!/usr/bin/env python3
"""job_storage_probe.py against the regression suite's storage_probe.py.

Every telemetry job runs it before and after the program. It never fails the
job, so a change in Testing/storage_probe.py that breaks it would only leave
records without a probe, and nothing would say so.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, *[".."] * 5))
PROBE = os.path.join(HERE, "..", "2026-WOIV-scripts", "job_storage_probe.py")


class StorageProbeJob(unittest.TestCase):
    def test_it_records_every_time_and_no_error(self):
        with tempfile.TemporaryDirectory(prefix="vv-probe-") as tmp:
            repo = os.path.join(tmp, "repo")
            os.makedirs(os.path.join(repo, "data"))
            os.symlink(os.path.join(REPO, "Testing"), os.path.join(repo, "Testing"))
            with open(os.path.join(repo, "data", "noise.silo"), "wb") as f:
                f.write(b"x" * (8 << 20))
            out = os.path.join(tmp, "probe.json")
            cmd = [sys.executable, "-I", PROBE, "--out", out, "--repo", repo]
            r = subprocess.run(
                cmd + ["--write-dir", tmp], capture_output=True, text=True, timeout=60
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out) as f:
                record = json.load(f)
        self.assertNotIn("storage_probe_error", record)
        for name in ("meta", "read", "write"):
            value = record.get(f"storage_probe_{name}_ms")
            self.assertIsInstance(value, (int, float), f"{name}: {record}")


if __name__ == "__main__":
    unittest.main()
