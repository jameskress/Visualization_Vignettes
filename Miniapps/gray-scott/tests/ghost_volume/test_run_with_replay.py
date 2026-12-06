#!/usr/bin/env python3
"""Unit tests for the AdiosCatalyst launcher in ghost_volume.py (#221).

No MPI, ParaView or AdiosCatalyst needed: the two launches are stand-in
shell commands, so these run everywhere ctest does.
"""
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ghost_volume as gv  # noqa: E402


class Verdict(unittest.TestCase):
    def test_one_side_failed(self):
        self.assertEqual(gv.replay_verdict(3, None), "miniapp")
        self.assertEqual(gv.replay_verdict(3, 0), "miniapp")
        self.assertEqual(gv.replay_verdict(None, 4), "AdiosReplay")
        self.assertEqual(gv.replay_verdict(0, 4), "AdiosReplay")

    def test_both_failed_names_both(self):
        # Both seen failed at one poll: the order is unknown, so neither
        # side may be named alone (CodeRabbit on #225).
        self.assertEqual(gv.replay_verdict(3, 4), "both")

    def test_running_and_success(self):
        self.assertEqual(gv.replay_verdict(None, None), "running")
        self.assertEqual(gv.replay_verdict(0, None), "running")
        self.assertIsNone(gv.replay_verdict(0, 0))

    def test_both_message_names_both_logs(self):
        msg = gv.replay_failure_message("both", "adioscatalyst", 4, Path("/w/d"))
        self.assertIn("run.log", msg)
        self.assertIn("replay.log", msg)
        self.assertIsNone(
            gv.replay_failure_message(None, "adioscatalyst", 4, Path("/w"))
        )
        self.assertIsNone(
            gv.replay_failure_message("miniapp", "adioscatalyst", 4, Path("/w"))
        )


class LaunchCleanup(unittest.TestCase):
    def test_simulation_stopped_when_replay_launch_raises(self):
        started = []
        real_popen = subprocess.Popen

        def recording_popen(*a, **k):
            p = real_popen(*a, **k)
            started.append(p)
            return p

        args = types.SimpleNamespace(
            mpiexec="/nonexistent/mpiexec-for-test",
            mpiexec_numproc_flag="-np",
            mpiexec_preflag=[],
            mpiexec_preflags="",
            adioscatalyst_dir="/nonexistent",
            catalyst_lib="/nonexistent",
        )
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            gv.subprocess, "Popen", side_effect=recording_popen
        ):
            with self.assertRaises(OSError):
                gv.run_with_replay(args, ["sleep", "60"], Path(tmp), 1)
        self.assertEqual(len(started), 1, "the simulation should have started")
        self.assertIsNotNone(
            started[0].poll(),
            "the simulation was left running after the replay launch failed",
        )


if __name__ == "__main__":
    unittest.main()
