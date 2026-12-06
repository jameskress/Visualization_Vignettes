#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_run_with_display.py -- Scripts/run_with_display.sh starts Xvfb without
# the command's LD_LIBRARY_PATH
#
# On Ibex compute nodes (6 Dec 2026) the ParaView module's Mesa on
# LD_LIBRARY_PATH made the system Xvfb crash in its GLX extension, so
# ParaView's ex11 never ran. A fake Xvfb on PATH records the environment it
# was started with; the real one is not needed.
#
# Author: James Kress, <james@jameskress.com>

import os
import stat
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "Scripts", "run_with_display.sh")

FAKE_XVFB = r"""#!/bin/bash
# Stand-in for Xvfb: note LD_LIBRARY_PATH, create the display socket path the
# script waits for, and remove it when told to stop.
echo "${LD_LIBRARY_PATH-<unset>}" > "$FAKE_XVFB_OUT"
sock="/tmp/.X11-unix/X${1#:}"
mkdir -p /tmp/.X11-unix 2>/dev/null
touch "$sock"
trap 'rm -f "$sock"; exit 0' TERM INT
while :; do sleep 0.1; done
"""


class RunWithDisplayEnvironment(unittest.TestCase):
    def setUp(self):
        if not os.access("/tmp/.X11-unix", os.W_OK) and os.path.exists(
            "/tmp/.X11-unix"
        ):
            self.skipTest("/tmp/.X11-unix is not writable here")
        self.tmp = tempfile.mkdtemp()
        fake = os.path.join(self.tmp, "Xvfb")
        with open(fake, "w") as handle:
            handle.write(FAKE_XVFB)
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        self.xvfb_out = os.path.join(self.tmp, "xvfb_env")
        self.cmd_out = os.path.join(self.tmp, "cmd_env")

    def run_script(self, **extra):
        env = dict(os.environ)
        env.pop("VV_XVFB_KEEP_LD_LIBRARY_PATH", None)
        env.update(
            PATH=self.tmp + os.pathsep + env.get("PATH", ""),
            LD_LIBRARY_PATH="/module/paraview/lib",
            FAKE_XVFB_OUT=self.xvfb_out,
            **extra
        )
        command = 'echo "$LD_LIBRARY_PATH" > "{0}"'.format(self.cmd_out)
        result = subprocess.run(
            ["bash", SCRIPT, "bash", "-c", command],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(self.xvfb_out) as handle:
            xvfb = handle.read().strip()
        with open(self.cmd_out) as handle:
            cmd = handle.read().strip()
        return xvfb, cmd

    def test_xvfb_starts_without_ld_library_path(self):
        xvfb, cmd = self.run_script()
        self.assertEqual(xvfb, "<unset>")
        # The command (pvbatch, visit) still needs the module's libraries.
        self.assertEqual(cmd, "/module/paraview/lib")

    def test_keep_switch_passes_it_through(self):
        xvfb, cmd = self.run_script(VV_XVFB_KEEP_LD_LIBRARY_PATH="1")
        self.assertEqual(xvfb, "/module/paraview/lib")
        self.assertEqual(cmd, "/module/paraview/lib")


if __name__ == "__main__":
    unittest.main()
