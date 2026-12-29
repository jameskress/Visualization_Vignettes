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
import signal
import stat
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "Scripts", "run_with_display.sh")

FAKE_XVFB = r"""#!/bin/bash
# Stand-in for Xvfb: note LD_LIBRARY_PATH, create the display socket path the
# script waits for, and remove it when told to stop.
echo "${LD_LIBRARY_PATH-<unset>}" > "$FAKE_XVFB_OUT"
sock="/tmp/.X11-unix/X${1#:}"
mkdir -p /tmp/.X11-unix 2>/dev/null
trap 'rm -f "$sock"; exit 0' TERM INT
touch "$sock"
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

    def test_a_stop_while_xvfb_starts_ends_it_and_starts_nothing(self):
        # CodeRabbit on #267: until the handler was set, just after the
        # command's start, a SIGTERM killed the wrapper alone: Xvfb and the
        # command stayed, and the job script cleaned up under them.
        slow = os.path.join(self.tmp, "Xvfb")
        started = os.path.join(self.tmp, "started")
        with open(slow, "w") as handle:
            handle.write(
                FAKE_XVFB.replace(
                    'touch "$sock"',
                    # Never ready: only the stop, or the wrapper's own limit
                    # of 20 s, can end this phase (CodeRabbit on #267).
                    'echo $$ > "' + started + '"; while :; do sleep 0.1; done',
                )
            )
        env = dict(
            os.environ,
            PATH=self.tmp + os.pathsep + os.environ.get("PATH", ""),
            FAKE_XVFB_OUT=self.xvfb_out,
        )
        proc = subprocess.Popen(
            ["bash", SCRIPT, "touch", self.cmd_out],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            if os.path.exists(started) and os.path.getsize(started):
                break
            time.sleep(0.02)
        with open(started) as handle:
            xvfb = int(handle.read())
        self.assertGreater(xvfb, 1)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=30), 143)
        self.assertFalse(os.path.exists(self.cmd_out))
        with self.assertRaises(OSError):  # it was stopped and waited for
            os.kill(xvfb, 0)

    def test_a_second_stop_while_xvfb_is_stopped_at_start_up_leaves_nothing(self):
        # CodeRabbit on #267: the second stop cut the clean-up's wait short,
        # so the wrapper was gone while Xvfb was still ending.
        slow = os.path.join(self.tmp, "Xvfb")
        started, ending, release = (
            os.path.join(self.tmp, name) for name in ("started", "ending", "release")
        )
        with open(slow, "w") as handle:
            handle.write(
                "#!/bin/bash\n"
                "end() {{ touch '{1}'; for i in $(seq 300); do "
                "[ -e '{2}' ] && break; sleep 0.1; done; exit 0; }}\n"
                "trap end TERM\n"
                "echo $$ > '{0}'\n"
                "while :; do sleep 0.1; done\n".format(started, ending, release)
            )
        os.chmod(slow, 0o755)
        env = dict(os.environ, PATH=self.tmp + os.pathsep + os.environ.get("PATH", ""))
        proc = subprocess.Popen(
            ["bash", SCRIPT, "touch", self.cmd_out],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def wait_for(path):
            deadline = time.time() + 30
            while time.time() < deadline and not (
                os.path.exists(path) and (path != started or os.path.getsize(path))
            ):
                time.sleep(0.02)
            self.assertTrue(os.path.exists(path), path)

        try:
            wait_for(started)
            with open(started) as handle:
                xvfb = int(handle.read())
            self.assertGreater(xvfb, 1)
            proc.send_signal(signal.SIGTERM)
            wait_for(ending)
            proc.send_signal(signal.SIGTERM)
            with self.assertRaises(subprocess.TimeoutExpired):
                proc.wait(timeout=2)  # Xvfb has not ended yet
        finally:
            with open(release, "w"):
                pass
        self.assertEqual(proc.wait(timeout=30), 143)
        self.assertFalse(os.path.exists(self.cmd_out))
        with self.assertRaises(OSError):
            os.kill(xvfb, 0)

    def test_a_second_stop_after_the_command_keeps_its_status(self):
        # Pre-review of #267: Slurm and the job script each send a stop, and
        # one that came while Xvfb was being stopped killed the wrapper.
        fake = os.path.join(self.tmp, "Xvfb")
        ending = os.path.join(self.tmp, "ending")
        release = os.path.join(self.tmp, "release")
        with open(fake, "w") as handle:
            handle.write(
                FAKE_XVFB.replace(
                    'rm -f "$sock"; exit',
                    'rm -f "$sock"; touch "{0}"; for i in $(seq 300); do '
                    '[ -e "{1}" ] && break; sleep 0.1; done; exit'.format(
                        ending, release
                    ),
                )
            )
        env = dict(
            os.environ,
            PATH=self.tmp + os.pathsep + os.environ.get("PATH", ""),
            FAKE_XVFB_OUT=self.xvfb_out,
        )
        proc = subprocess.Popen(
            ["bash", SCRIPT, "bash", "-c", "exit 7"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 30
        while not os.path.exists(ending) and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(os.path.exists(ending))
        proc.send_signal(signal.SIGTERM)
        # Only now may Xvfb go: the stop always finds the clean-up at work.
        open(release, "w").close()
        self.assertEqual(proc.wait(timeout=30), 7)


if __name__ == "__main__":
    unittest.main()
