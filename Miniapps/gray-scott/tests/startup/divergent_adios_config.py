#!/usr/bin/env python3
"""adios_config readable on one rank and not another must stop the run with
an error, not hang (#225 review).

Two ranks in one MPMD launch with different working directories: the
relative adios_config exists only in rank 0's. Before the fix rank 0 went on
while rank 1 waited to abort, and the job hung with no message. Needs Open
MPI's mpiexec (-wdir per app context); CMake adds the test only then.

    divergent_adios_config.py <gray-scott> <settings template> <mpiexec>
        [--mpiexec-preflag=ITEM ...] [--mpiexec-preflags=STRING]

As in the other Python MPI checks (#139): each --mpiexec-preflag is one
FindMPI MPIEXEC_PREFLAGS item kept whole, --mpiexec-preflags is
GS_TEST_MPIEXEC_PREFLAGS split like a shell would.
"""
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    exe, template, mpiexec = sys.argv[1:4]
    preflags = []
    for a in sys.argv[4:]:
        if a.startswith("--mpiexec-preflag="):
            preflags.append(a.split("=", 1)[1])
        elif a.startswith("--mpiexec-preflags="):
            preflags += shlex.split(a.split("=", 1)[1])
        else:
            sys.exit(f"unknown argument: {a}")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "A").mkdir()
        (tmp / "B").mkdir()
        s = json.loads(Path(template).read_text())
        s.update(adios_config="cfg.xml", catalyst_implementation="adios", steps=10)
        (tmp / "settings.json").write_text(json.dumps(s))
        (tmp / "A" / "cfg.xml").write_text("<adios-config/>\n")
        app = [exe, f"--settings-file={tmp / 'settings.json'}"]
        cmd = [mpiexec, *preflags, "-np", "1", "-wdir", str(tmp / "A"), *app] + [
            ":",
            "-np",
            "1",
            "-wdir",
            str(tmp / "B"),
            *app,
        ]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            sys.exit("FAIL: hung for 60 s; the ranks did not agree to stop")
    out = p.stdout + p.stderr
    if p.returncode == 0:
        sys.exit("FAIL: the run went on with adios_config unreadable on rank 1\n" + out)
    if (
        'Error (rank 1): catalyst_implementation "adios": adios_config "cfg.xml" cannot be read'
        not in out
    ):
        sys.exit("FAIL: no error from the rank that could not read it\n" + out)
    print("ok: stopped with rank 1's error")


if __name__ == "__main__":
    main()
