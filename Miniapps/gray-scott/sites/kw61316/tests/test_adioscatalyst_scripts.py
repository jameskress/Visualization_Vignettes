#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_adioscatalyst_scripts.py -- the AdiosCatalyst build, run and job
# scripts of every site (#224)
#
# Stand-ins replace gray-scott, AdiosReplay and the launchers, so this needs
# only Python and bash. What the real programs do is the ghost volume test's.
#
# Author: James Kress, <james@jameskress.com>

import json
import os
import re
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SITES = Path(__file__).resolve().parents[2]
RUN = SITES / "run-adioscatalyst.sh"
BUILD = SITES / "build-adioscatalyst.sh"


def write_exe(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


class Scripts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve()
        self.run_dir = self.d / "run"
        (self.d / "ac/lib/catalyst").mkdir(parents=True)
        (self.d / "pv/lib/catalyst").mkdir(parents=True)
        self.programs(
            "echo $* $CATALYST_IMPLEMENTATION_NAME",
            "echo $* $CATALYST_IMPLEMENTATION_NAME $CATALYST_IMPLEMENTATION_PATHS",
        )
        self.env = dict(
            os.environ,
            GS_EXE=str(self.d / "gray-scott"),
            ADIOSCATALYST_DIR=str(self.d / "ac"),
            PARAVIEW_CATALYST_LIB=str(self.d / "pv/lib/catalyst"),
            SIM_LAUNCH="env",
            REPLAY_LAUNCH="env",
        )

    def programs(self, simulation, replay):
        write_exe(self.d / "gray-scott", simulation + "\n")
        write_exe(self.d / "ac/bin/AdiosReplay", replay + "\n")

    def bash(self, *args, **env):
        return subprocess.run(
            ["bash", *map(str, args)],
            cwd=SITES.parent,
            env=dict(self.env, **env),
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_both_programs_share_one_prepared_directory(self):
        r = self.bash(RUN, self.run_dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        # The Catalyst script runs from there: nobody else may change it.
        self.assertEqual(self.run_dir.stat().st_mode & 0o777, 0o700)
        s = json.loads((self.run_dir / "settings.json").read_text())
        self.assertEqual(s["catalyst_implementation"], "adios")
        self.assertEqual(s["catalyst_lib_path"], str(self.d / "ac/lib/catalyst"))
        for key in ("adios_config", "catalyst_script_path"):
            self.assertTrue((self.run_dir / s[key]).is_file(), key)
        simulation = (self.run_dir / "simulation.log").read_text().split()
        self.assertEqual(simulation, ["--settings-file=settings.json"])
        replay = (self.run_dir / "replay.log").read_text().split()
        self.assertEqual(
            replay,
            [
                s["adios_config"],
                s["output_file_name"],
                "paraview",
                self.env["PARAVIEW_CATALYST_LIB"],
            ],
        )

    def test_a_failed_program_stops_the_other(self):
        for simulation, replay in (
            ("exit 7", "exec sleep 50"),
            ("exec sleep 50", "exit 7"),
        ):
            with self.subTest(simulation=simulation):
                self.programs(simulation, replay)
                start = time.monotonic()
                r = self.bash(RUN, self.d / f"run-{simulation.split()[0]}")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("status 7", r.stdout)
                self.assertLess(time.monotonic() - start, 20)

    def test_a_program_ended_by_a_signal_stops_the_other(self):
        # wait -n misses one that ended before the call: too rare to see here.
        self.assertNotRegex(RUN.read_text(), r"(?m)^[^#\n]*\bwait -n")
        for name, status in (("SEGV", 139), ("TERM", 143)):
            with self.subTest(signal=name):
                self.programs(f"kill -{name} $$", "exec sleep 50")
                start = time.monotonic()
                r = self.bash(RUN, self.d / f"run-{name}")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(f"simulation status {status}", r.stdout)
                self.assertLess(time.monotonic() - start, 20)

    def test_a_late_failure_is_reported(self):
        self.programs("exit 0", "sleep 1; exit 7")
        r = self.bash(RUN, self.run_dir)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("AdiosReplay status 7", r.stdout)

    def test_statuses_in_posix_mode(self):
        # With POSIXLY_CORRECT set, Bash forgets a status once wait gave it.
        for n, (simulation, replay, statuses) in enumerate(
            (
                ("exit 0", "exit 0", (0, 0)),
                ("exit 0", "sleep 2; exit 7", (0, 7)),
                ("sleep 2; exit 7", "exit 0", (7, 0)),
                ("exit 7", "exec sleep 50", (7, 143)),
                ("exec sleep 50", "exit 7", (143, 7)),
            )
        ):
            with self.subTest(simulation=simulation, replay=replay):
                self.programs(simulation, replay)
                r = self.bash(RUN, self.d / f"run-{n}", POSIXLY_CORRECT="1")
                self.assertIn(
                    "simulation status %d, AdiosReplay status %d," % statuses, r.stdout
                )
                self.assertEqual(r.returncode == 0, statuses == (0, 0))

    def test_stopping_the_script_stops_both_programs(self):
        pids = [self.d / "sim.pid", self.d / "replay.pid"]
        self.programs(*(f"echo $$ > {p}; exec sleep 50" for p in pids))
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(signal=sig.name):
                for p in pids:
                    p.unlink(missing_ok=True)
                # Bash cannot trap a signal ignored at its start, as nohup or
                # & leave it: one handled here is back to its default there.
                old = signal.signal(sig, lambda *_: None)
                self.addCleanup(signal.signal, sig, old)
                script = subprocess.Popen(
                    ["bash", str(RUN), str(self.d / f"run-{sig.name}")],
                    env=self.env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.addCleanup(script.kill)
                self.assertTrue(
                    self.within(
                        20, lambda: all(p.exists() and p.read_text() for p in pids)
                    )
                )
                # The script's own process only, never a group.
                script.send_signal(sig)
                self.assertNotEqual(script.wait(timeout=10), 0)
                for p in pids:
                    proc = Path("/proc") / p.read_text().strip()
                    self.assertTrue(
                        self.within(10, lambda: not proc.exists()),
                        f"{p.stem} still runs",
                    )

    @staticmethod
    def within(seconds, condition):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            time.sleep(0.05)
        return condition()

    def test_an_existing_directory_is_refused(self):
        self.run_dir.mkdir()
        r = self.bash(RUN, self.run_dir)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("must be a new directory", r.stderr)

    def job(self, site, nodes, **modules):
        """Run a site's job script with stand-ins for Slurm and the modules;
        returns the result and the launch command of each program."""
        # What the modules set: builds of the site's stack, unless given.
        stack = {k: str(self.d / k) for k in ("pv", "catalyst", "adios2")} | modules
        log = self.d / "launch.log"
        log.unlink(missing_ok=True)
        launcher = f'echo "$*" >> {log}\n'
        for name in ("srun", "mpirun"):
            write_exe(self.d / "bin" / name, launcher)
        write_exe(self.d / "bin/scontrol", f"printf '%s\\n' {nodes}\n")
        # The script with this directory as the site's software stack.
        text = (SITES / site / "run-adioscatalyst.sbat").read_text()
        text, n = re.subn(r"(?m)^S=/sw/.*$", f"S={self.d}", text)
        self.assertEqual(n, 1)
        script = self.d / f"{site}.sbat"
        script.write_text(text)
        r = self.bash(
            script,
            PATH=f"{self.d / 'bin'}:{os.environ['PATH']}",
            PARAVIEW_DIR=stack["pv"],
            EBROOTPARAVIEW=stack["pv"],
            catalyst_DIR=stack["catalyst"],
            ADIOS2_DIR=stack["adios2"],
            PE_ENV="GNU",
            SLURM_JOB_ID="1",
            SLURM_JOB_NODELIST="x",
            SLURM_NTASKS_PER_NODE="8",
            RUN_DIR=str(self.run_dir),
            **{"BASH_FUNC_module%%": "() { :; }"},
        )
        lines = log.read_text().splitlines() if log.exists() else []
        sim = [x for x in lines if "gray-scott" in x]
        replay = [x for x in lines if "AdiosReplay" in x]
        return r, sim, replay

    def test_jobs_put_the_programs_on_separate_nodes(self):
        want = {
            "shaheen": ("--nodelist=n1,n2 --nodes=2 ", "--nodelist=n3 --nodes=1 "),
            "ibex": ("--map-by node --host n1:8,n2:8 ", "--host n3:8 "),
        }
        for site, (sim_nodes, replay_node) in want.items():
            with self.subTest(site=site):
                self.run_dir = self.d / site
                r, sim, replay = self.job(site, "n1 n2 n3")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual((len(sim), len(replay)), (1, 1))
                self.assertIn(sim_nodes, sim[0])
                self.assertIn(replay_node, replay[0])
                if site == "shaheen":
                    # A one-node step gets no VNI, so no RDMA, without this.
                    for launch in (sim[0], replay[0]):
                        self.assertIn("job_vni,single_node_vni", launch)

    def test_jobs_refuse_one_node(self):
        for site in ("shaheen", "ibex"):
            with self.subTest(site=site):
                r, sim, replay = self.job(site, "n1")
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(sim + replay, [])

    def test_jobs_refuse_builds_of_another_stack(self):
        # A failed module load leaves the submitting shell's build in place.
        for site in ("shaheen", "ibex"):
            for module in ("pv", "catalyst", "adios2"):
                with self.subTest(site=site, module=module):
                    r, sim, replay = self.job(site, "n1 n2", **{module: "/other"})
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("did not load", r.stderr)
                    self.assertEqual(sim + replay, [])

    def test_build_refuses_catalyst_2_0(self):
        cat, adios = self.d / "catalyst", self.d / "adios2"
        for f in (cat / "catalyst-config.cmake", adios / "adios2-config.cmake"):
            f.parent.mkdir()
            f.touch()
        (cat / "catalyst-config-version.cmake").write_text(
            'set(PACKAGE_VERSION "2.0.0")\n'
        )
        r = self.bash(
            BUILD,
            self.d / "src",
            self.d / "install",
            catalyst_DIR=str(cat),
            ADIOS2_DIR=str(adios),
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs 2.1 or newer", r.stderr)
        self.assertFalse((self.d / "src").exists())


if __name__ == "__main__":
    unittest.main()
