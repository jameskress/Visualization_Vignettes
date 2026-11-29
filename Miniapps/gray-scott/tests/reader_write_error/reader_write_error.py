#!/usr/bin/env python3
"""A failed write in the in transit reader reports its cause and aborts (#199).

On the hero3072 ADIOS2 data runs a full quota made BP5's TwoLevelShm
aggregators throw from EndStep while the other reader ranks waited in the
step's collectives. The exception unwound into the backend's destructor,
whose Close() is collective, so the job died with "PMPI_Gather: Message
truncated" (MPICH) or hung, and the real error was never printed.

This test makes the same thing happen on purpose. The simulation writes a
small BP5 file; the analysis reader (adios_writer backend, 4 ranks, 2 BP5
aggregators) reads it back and writes it out again, and
GS_READER_TEST_FAIL_WRITE makes ranks 0 and 2, the two aggregators, throw a
simulated ENOSPC instead of ending their first write step, while ranks 1
and 3 go into EndStep's collectives. It passes when:

* a control run without the hook exits 0 and prints no error;
* with the hook, the job ends within --timeout seconds with a non-zero
  status, a failing rank prints the error with its errno (the first abort
  may kill the other before it prints), and no MPI collective error
  (Message truncated) appears.

Before the fix the hooked run hangs in Close() (Open MPI) or dies with the
MPI error (MPICH), and never prints the error text.

    reader_write_error.py --sim <gray-scott> --reader <analysis-reader> --workdir <dir>
"""

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
GSDIR = HERE.parent.parent

ADIOS2_XML = """<?xml version="1.0"?>
<adios-config>
  <io name="SimulationOutput"><engine type="BP5"/></io>
  <io name="AnalysisOutput">
    <engine type="BP5">
      <!-- Two aggregators on four ranks, as at scale: some ranks write a
           subfile, the others only send to them. -->
      <parameter key="NumAggregators" value="2"/>
    </engine>
  </io>
</adios-config>
"""

# The BP5 aggregators of 4 ranks with NumAggregators=2. With Open MPI the
# old code hung for exactly these (failing ranks 1 or 3 instead happened to
# get through the mismatched collectives and print).
FAIL_RANKS = (0, 2)


def run(cmd, cwd, timeout, env=None):
    """Runs cmd in its own process group; kills the group on a timeout.

    Returns (status or None on a timeout, combined output, seconds)."""
    t0 = time.monotonic()
    p = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        return None, out, time.monotonic() - t0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sim", required=True, help="gray-scott executable")
    ap.add_argument("--reader", required=True, help="analysis-reader executable")
    ap.add_argument("--workdir", required=True, help="scratch directory (emptied)")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--mpiexec", default="mpirun")
    ap.add_argument("--mpiexec-numproc-flag", default="-np")
    # FindMPI's MPIEXEC_PREFLAGS, one item each, before --mpiexec-preflags.
    ap.add_argument("--mpiexec-preflag", action="append", default=[])
    ap.add_argument("--mpiexec-preflags", default="")
    args = ap.parse_args()

    work = Path(args.workdir)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    (work / "adios2.xml").write_text(ADIOS2_XML)

    s = json.loads(
        (GSDIR / "configs/miniapp-settings/settings-adios-localcopy.json").read_text()
    )
    s.update(L=16, steps=20, plotgap=10, output_file_name="in.bp", perf_dir="perf")
    (work / "sim.json").write_text(json.dumps(s, indent=1))
    r = dict(s, output_file_name="out")  # the reader writes out.bp
    (work / "reader.json").write_text(json.dumps(r, indent=1))

    def mpi(np_):
        return (
            [args.mpiexec, args.mpiexec_numproc_flag, str(np_)]
            + args.mpiexec_preflag
            + shlex.split(args.mpiexec_preflags)
        )

    status, out, _ = run(mpi(2) + [args.sim, "--settings-file=sim.json"], work, 300)
    if status != 0:
        print(out)
        print(f"FAIL: the simulation did not write its input (status {status})")
        return 1

    reader = [args.reader, "--file", "in.bp", "--settings", "reader.json"]
    reader += ["--output-type", "adios_writer"]
    env = dict(os.environ)
    env.pop("GS_READER_TEST_FAIL_WRITE", None)

    failures = []

    # Control: without the hook nothing changes.
    status, out, secs = run(mpi(4) + reader, work, args.timeout, env)
    if status != 0 or "Fatal error" in out:
        print(out)
        failures.append(f"control run: status {status} after {secs:.1f} s")
    else:
        print(f"control run: status 0 in {secs:.1f} s")

    # A write failure on the aggregators only.
    shutil.rmtree(work / "out.bp", ignore_errors=True)
    env["GS_READER_TEST_FAIL_WRITE"] = ",".join(str(x) for x in FAIL_RANKS)
    status, out, secs = run(mpi(4) + reader, work, args.timeout, env)
    print(out)
    if status is None:
        failures.append(
            f"hooked run: still running after {args.timeout:.0f} s (hang), killed"
        )
    elif status == 0:
        failures.append("hooked run: exited 0 after a write failure")
    # The first rank to abort takes the others down, often before they can
    # print, so one failing rank's line is enough; it must name the cause.
    pat = (
        r"\[analysis-reader rank (\d+)\] Fatal error: ADIOS2 write of step \d+ "
        r"to out\.bp failed.*simulated write failure.*errno 28"
    )
    printed = {int(m) for m in re.findall(pat, out)}
    if not printed:
        failures.append("hooked run: no rank printed the write error")
    elif not printed <= set(FAIL_RANKS):
        failures.append(f"hooked run: ranks {sorted(printed)} printed the error")
    if re.search(r"Message truncated|MPI_ERR_TRUNCATE", out):
        failures.append("hooked run: an MPI collective mismatch was reported")
    if status is not None:
        print(f"hooked run: status {status} in {secs:.1f} s")

    for f in failures:
        print("FAIL:", f)
    if not failures:
        print("PASS: the write error was printed and the job aborted")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
