#!/usr/bin/env python3
"""A run that asks for Kombyne and cannot use it must stop with an error.

Before the fix such a run finished with exit code 0 and wrote no output.
Every build: the pipeline file is not set, missing, or not valid YAML. A stub
build (ENABLE_KOMBYNE_STUB) as well: libkombyne.so cannot be loaded, lacks the
Kombyne functions (on both ranks, or on one only: the other must not wait for
it), is turned off with KB_ENABLED=0, or fails at a step. No case needs a real
libkombyne.so, so a stub build runs its cases without Kombyne; the invalid
file needs a Kombyne to parse it, so a stub build skips that one.

    kombyne_failures.py <gray-scott> <settings template> <mpiexec>
        [--stub --fake-lib-dir=DIR --failing-lib-dir=DIR]
        [--mpiexec-numproc-flag=FLAG]
        [--mpiexec-preflag=ITEM ...] [--mpiexec-preflags=STRING]

--fake-lib-dir holds a libkombyne.so without any Kombyne function,
--failing-lib-dir one whose kb_simulation_execute returns an error. The
--mpiexec-* arguments are as in the other Python MPI checks (#139).
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("template")
    ap.add_argument("mpiexec")
    ap.add_argument("--stub", action="store_true")
    ap.add_argument("--fake-lib-dir")
    ap.add_argument("--failing-lib-dir")
    ap.add_argument("--mpiexec-numproc-flag", default="-n")
    ap.add_argument("--mpiexec-preflag", action="append", default=[])
    ap.add_argument("--mpiexec-preflags", default="")
    a = ap.parse_args()
    if a.stub and not (a.fake_lib_dir and a.failing_lib_dir):
        ap.error("--stub needs --fake-lib-dir and --failing-lib-dir")
    launch = [
        a.mpiexec,
        a.mpiexec_numproc_flag,
        "2",
        *a.mpiexec_preflag,
        *shlex.split(a.mpiexec_preflags),
    ]

    # name, pipeline file, extra environment, text the error must contain
    cases = [
        ("unset", "", {}, "needs kombynelite_script_path"),
        (
            "missing",
            "nope.yaml",
            {},
            'kombynelite_script_path "nope.yaml" cannot be read',
        ),
    ]
    if a.stub:
        # Keep the rest of LD_LIBRARY_PATH: MPI or the compiler may need it.
        path = [d for d in os.environ.get("LD_LIBRARY_PATH", "").split(":") if d]
        # A file that is no library, found first: the loader stops there, so a
        # Kombyne installed on the system cannot be found instead.
        broken = ":".join(["broken", *path])
        fake = ":".join([a.fake_lib_dir, *path])
        failing = ":".join([a.failing_lib_dir, *path])
        cases += [
            (
                "no usable library",
                "ok.yaml",
                {"LD_LIBRARY_PATH": broken},
                "cannot load libkombyne.so",
            ),
            (
                "not Kombyne",
                "ok.yaml",
                {"LD_LIBRARY_PATH": fake},
                "lacks functions of the Kombyne API",
            ),
            (
                "failed step",
                "ok.yaml",
                {"LD_LIBRARY_PATH": failing},
                "Kombyne execute failed at step",
            ),
            (
                "turned off",
                "ok.yaml",
                {"KB_ENABLED": "0"},
                "KB_ENABLED=0 turns Kombyne off",
            ),
        ]
    else:
        cases.append(
            ("invalid", "bad.yaml", {}, 'could not load the pipeline file "bad.yaml"')
        )

    exe = [a.exe, "--settings-file=settings.json"]
    commands = {name: [*launch, *exe] for name, *_ in cases}
    if a.stub:
        # One rank per library, as separate programs of one job. Only Open MPI's
        # mpiexec is known to start that; srun, for one, does not.
        version = subprocess.run(
            [a.mpiexec, "--version"], capture_output=True, text=True
        ).stdout
        if "Open MPI" in version or "OpenRTE" in version:
            one = [a.mpiexec_numproc_flag, "1", "env"]
            cases.append(
                (
                    "not Kombyne on rank 1",
                    "ok.yaml",
                    {},
                    "Error (rank 1): libkombyne.so lacks functions",
                )
            )
            commands["not Kombyne on rank 1"] = [
                *[a.mpiexec, *a.mpiexec_preflag, *shlex.split(a.mpiexec_preflags)],
                *[*one, f"LD_LIBRARY_PATH={failing}", *exe, ":"],
                *[*one, f"LD_LIBRARY_PATH={fake}", *exe],
            ]

    failed = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "broken").mkdir()
        (tmp / "broken/libkombyne.so").write_text("not a library\n" * 100)
        (tmp / "ok.yaml").write_text("pipelines: []\n")
        (tmp / "bad.yaml").write_text('pipelines: [ {type: "slice", \n')
        for name, script, extra, want in cases:
            s = json.loads(Path(a.template).read_text())
            s.update(
                L=16,
                steps=10,
                plotgap=5,
                output_type="kombyne",
                kombynelite_script_path=script,
            )
            (tmp / "settings.json").write_text(json.dumps(s))
            env = {k: v for k, v in os.environ.items() if k != "KB_ENABLED"}
            env.update(extra)
            try:
                p = subprocess.run(
                    commands[name],
                    cwd=tmp,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
            except subprocess.TimeoutExpired:
                failed.append(f"{name}: hung for 30 s")
                continue
            out = p.stdout + p.stderr
            if p.returncode == 0:
                failed.append(f"{name}: the run ended with exit code 0\n{out[-2000:]}")
            elif want not in out:
                failed.append(f"{name}: no error with '{want}'\n{out[-2000:]}")
            else:
                print(f"ok: {name}")
    if failed:
        sys.exit("FAIL: " + "\nFAIL: ".join(failed))


if __name__ == "__main__":
    main()
