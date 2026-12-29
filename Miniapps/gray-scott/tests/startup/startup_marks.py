#!/usr/bin/env python3
"""Start-up marks in the performance record (#255, schema 5).

Runs gray-scott on two ranks with output_type "none" and checks
metadata.json "startup" (six marks, each the min and max over the ranks of a
Unix time) and summary.json "startup_after_loop" (rank 0's first step and
first output). A second run with every step a burn-in step has no output,
so first_output_done must be null.

With --reader (builds with ADIOS2), the simulation also writes a small BP5
file that the analysis reader reads on two ranks with its readonly backend;
its reader_timers/metadata.json must hold the same six marks.

    startup_marks.py <gray-scott> <settings-none.json> <mpiexec>
        [--reader=<analysis-reader>]
        [--mpiexec-numproc-flag=FLAG] [--mpiexec-preflag=ITEM ...]
        [--mpiexec-preflags=STRING]

As in the other Python MPI checks (#139): each --mpiexec-preflag is one
FindMPI MPIEXEC_PREFLAGS item kept whole, --mpiexec-preflags is
GS_TEST_MPIEXEC_PREFLAGS split like a shell would.
"""
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

MARKS = [
    "process_start",
    "mpi_init_done",
    "comm_split_done",
    "restart_read_done",
    "writer_open_done",
    "loop_start",
]
# Keys summary.json had before schema 5: still there, unchanged in kind.
SUMMARY_KEYS = [
    "schema_version",
    "ranks",
    "timers_enabled",
    "steps_run",
    "loop_wall_s",
    "loop_wall_per_step_ms",
    "rss_high_water_MB",
]

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
    return cond


# Four launches at most, so a hang fails here, with a FAIL line, before
# CTest's TIMEOUT 300 kills the test.
LAUNCH_TIMEOUT_S = 60


# After the timeout: how long the launch has to stop on SIGTERM before
# SIGKILL, and how long its output pipes are read after that.
TERM_GRACE_S = 5
PIPE_WAIT_S = 10


def session_members(sid):
    """Pids of the live processes in session sid, or None without /proc."""
    if not os.path.isdir("/proc/self"):
        return None
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
            if int(fields[3]) == sid and fields[0] != "Z":
                pids.append(int(entry))
        except (OSError, IndexError, ValueError):
            pass  # gone already
    return pids


def signal_session(sid, sig):
    """Send sig to every process in session sid. Open MPI gives each rank a
    process group of its own, so the launcher's group alone misses them;
    they stay in its session. Without /proc, the group is all there is.
    Never session 1 or less, nor this script's own: killpg(1) is kill(-1),
    every process the user owns."""
    if not isinstance(sid, int) or sid <= 1 or sid == os.getsid(0):
        return
    try:
        os.killpg(sid, sig)
    except OSError:
        pass  # the group is gone; ranks in groups of their own may not be
    for pid in session_members(sid) or []:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def kill_session(sid):
    """Stop the launch in session sid: SIGTERM first, which srun and mpiexec
    pass on to their ranks (under srun the ranks are not in this session at
    all), then SIGKILL whatever is left after TERM_GRACE_S."""
    signal_session(sid, signal.SIGTERM)
    deadline = time.monotonic() + TERM_GRACE_S
    while time.monotonic() < deadline:
        members = session_members(sid)
        if members == []:
            return
        time.sleep(0.1)
    for _ in range(3):  # a rank forking as it dies gets a second pass
        signal_session(sid, signal.SIGKILL)
        time.sleep(0.1)
        if not session_members(sid):
            return


def as_text(output):
    """TimeoutExpired's partial output: bytes, even from a text-mode Popen."""
    if isinstance(output, bytes):
        return output.decode(errors="replace")
    return output or ""


# Signals that end this script: Ctrl-C, and timeout(1), a cancelled CI job
# or a closed terminal. Python's default action for SIGTERM and SIGHUP ends
# the process at once, and the launch, in a session of its own, would not
# get any of them. So while a launch is held, one handler records each
# signal and, only while the launch is running (not while it is being
# started or stopped), turns it into KeyboardInterrupt or SystemExit; the
# launch is stopped first either way. A signal this script was started
# with ignored (nohup) stays ignored.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def _exit_for(signum):
    if signum == signal.SIGINT:
        return KeyboardInterrupt()
    return SystemExit(128 + signum)


class _Signals:
    def __init__(self):
        self.pending = []
        self.running = False

    def __call__(self, signum, frame):
        self.pending.append(signum)
        if self.running:
            self.running = False
            raise _exit_for(signum)

    def start(self):
        """The launch is held: act on a signal now, and on one that came
        while it was being started."""
        self.running = True
        if self.pending:
            self.running = False
            raise _exit_for(self.pending[0])


def _set_handlers(handlers):
    """Install {signal: handler}; returns the handlers they replace. Only
    the main thread may set them, so elsewhere this does nothing. A handler
    not set from Python (None) cannot be put back, so it is left alone."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    return {
        sig: signal.signal(sig, handler)
        for sig, handler in handlers.items()
        if signal.getsignal(sig) is not None
    }


def launch_and_wait(cmd, what, cwd):
    """Run one launch in its own session. If it does not exit in time, or
    this script is stopped, stop the whole session: mpiexec and the ranks it
    started, which would otherwise run on into later tests."""
    signals = _Signals()
    previous = _set_handlers(
        {
            sig: signals
            for sig in STOP_SIGNALS
            if signal.getsignal(sig) is not signal.SIG_IGN
        }
    )
    try:
        done = _launch_and_wait(cmd, what, cwd, signals)
    finally:
        _set_handlers(previous)
    if signals.pending:  # came as the launch ended: end as it would have
        raise _exit_for(signals.pending[0])
    return done


def _launch_and_wait(cmd, what, cwd, signals):
    p = None
    try:
        p = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        signals.start()
        out, err = p.communicate(timeout=LAUNCH_TIMEOUT_S)
    except BaseException as exc:
        # From here a signal is only recorded, so it cannot cut the
        # clean-up short.
        signals.running = False
        out, err = _stop_launch(p) if p is not None else ("", "")
        if isinstance(exc, subprocess.TimeoutExpired):
            message = (
                f"FAIL: {what} did not exit within {LAUNCH_TIMEOUT_S} s\n{out}{err}"
            )
            if not signals.pending:
                sys.exit(message)
            # Stopped during the clean-up: report, then end as that signal.
            print(message, file=sys.stderr)
            raise _exit_for(signals.pending[0])
        # Stopped by a signal: that ends the script, and any later signal
        # recorded in the clean-up adds nothing. An error (Popen failing,
        # say) with a signal recorded ends the script as that signal.
        if signals.pending and not isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise _exit_for(signals.pending[0]) from exc
        raise
    signals.running = False
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _stop_launch(p):
    """Stop launch p's session; returns the output it wrote."""
    kill_session(p.pid)
    try:
        return p.communicate(timeout=PIPE_WAIT_S)
    except subprocess.TimeoutExpired as held:
        # Something outside the session (a helper that called setsid)
        # still holds the output open: keep what was read, stop reading.
        p.stdout.close()
        p.stderr.close()
        out, err = as_text(held.stdout), as_text(held.stderr)
        err += "(output read so far only: its pipes are still held open)\n"
        try:
            p.wait(timeout=PIPE_WAIT_S)
        except subprocess.TimeoutExpired:
            err += "(the launcher did not exit after SIGKILL)\n"
        return out, err


def run(exe, template, launch, tmp, name, **settings):
    s = json.loads(Path(template).read_text())
    s.update(L=16, steps=20, plotgap=5, perf_dir=str(tmp / name))
    s.update(settings)
    path = tmp / f"{name}.json"
    path.write_text(json.dumps(s))
    t0 = time.time()
    p = launch_and_wait([*launch, exe, f"--settings-file={path}"], name, tmp)
    t1 = time.time()
    if p.returncode != 0:
        sys.exit(
            f"FAIL: {name}: gray-scott exited {p.returncode}\n{p.stdout}{p.stderr}"
        )
    dirs = sorted((tmp / name).iterdir())
    if len(dirs) != 1:
        sys.exit(f"FAIL: {name}: expected one run directory, found {dirs}")
    meta = json.loads((dirs[0] / "metadata.json").read_text())
    summary = json.loads((dirs[0] / "summary.json").read_text())
    return meta, summary, t0, t1


ADIOS2_XML = """<?xml version="1.0"?>
<adios-config>
  <io name="SimulationOutput"><engine type="BP5"/></io>
</adios-config>
"""


def run_reader(exe, reader, template, launch, tmp):
    """The simulation writes in.bp; the reader reads it. Returns the
    reader's metadata and the times around its launch."""
    (tmp / "adios2.xml").write_text(ADIOS2_XML)
    s = json.loads(Path(template).read_text())
    s.update(
        L=16,
        steps=20,
        plotgap=10,
        output_type="adios",
        output_file_name="in.bp",
        adios_config="adios2.xml",
        perf_dir=str(tmp / "reader_sim"),
    )
    (tmp / "reader_sim.json").write_text(json.dumps(s))
    p = launch_and_wait(
        [*launch, exe, "--settings-file=reader_sim.json"], "reader input", tmp
    )
    if p.returncode != 0:
        sys.exit(
            f"FAIL: reader input: gray-scott exited {p.returncode}\n{p.stdout}{p.stderr}"
        )
    t0 = time.time()
    p = launch_and_wait(
        [*launch, reader, "--file", "in.bp", "--settings", "reader_sim.json"]
        + ["--output-type", "readonly"],
        "analysis-reader",
        tmp,
    )
    t1 = time.time()
    if p.returncode != 0:
        sys.exit(f"FAIL: analysis-reader exited {p.returncode}\n{p.stdout}{p.stderr}")
    return json.loads((tmp / "reader_timers" / "metadata.json").read_text()), t0, t1


def check_startup(name, meta, t0, t1, schema=True):
    if schema:
        check(
            meta.get("schema_version") == 5, f"{name}: metadata schema_version is not 5"
        )
    st = meta.get("startup")
    if not check(
        isinstance(st, dict), f"{name}: metadata.json has no 'startup' object"
    ):
        return None
    check(st.get("clock") == "unix_s", f"{name}: startup.clock is not 'unix_s'")
    prev = None
    for m in MARKS:
        v = st.get(m)
        if not check(
            isinstance(v, dict)
            and isinstance(v.get("min"), (int, float))
            and isinstance(v.get("max"), (int, float)),
            f"{name}: startup.{m} is not {{min, max}} numbers: {v!r}",
        ):
            return None
        check(v["min"] <= v["max"], f"{name}: startup.{m} min > max")
        # Whole seconds of slack: the launcher's clock reading and ours
        # are on the same host, but process start precedes main() a little.
        check(
            t0 - 1.0 <= v["min"] and v["max"] <= t1 + 1.0,
            f"{name}: startup.{m} {v} is outside the run ({t0:.3f} to {t1:.3f})",
        )
        if prev is not None:
            # Each rank takes the marks in order, so both min and max do.
            check(
                prev[1]["min"] <= v["min"] and prev[1]["max"] <= v["max"],
                f"{name}: startup.{m} comes before {prev[0]}",
            )
        prev = (m, v)
    # Both programs take restart_read_done after their set-up (the
    # simulation's settings, allocation, ADIOS2 and any checkpoint read; the
    # reader's options and settings file), so that set-up is never counted
    # as opening the backend.
    check(
        st["restart_read_done"]["max"] > st["comm_split_done"]["max"],
        f"{name}: restart_read_done should come after the set-up, not at "
        "comm_split_done",
    )
    return st


def check_after_loop(name, summary, st, expect_output):
    for k in SUMMARY_KEYS:
        check(k in summary, f"{name}: summary.json lost '{k}'")
    check(
        summary.get("schema_version") == 5, f"{name}: summary schema_version is not 5"
    )
    a = summary.get("startup_after_loop")
    if not check(
        isinstance(a, dict), f"{name}: summary.json has no 'startup_after_loop'"
    ):
        return
    check(
        a.get("clock") == "unix_s", f"{name}: startup_after_loop.clock is not 'unix_s'"
    )
    first_step = a.get("first_step_done")
    first_out = a.get("first_output_done")
    check(
        isinstance(first_step, (int, float)),
        f"{name}: first_step_done is not a number: {first_step!r}",
    )
    if st and isinstance(first_step, (int, float)):
        check(
            first_step >= st["loop_start"]["min"],
            f"{name}: first_step_done is before loop_start",
        )
    if expect_output:
        if (
            check(
                isinstance(first_out, (int, float)),
                f"{name}: first_output_done is not a number: {first_out!r}",
            )
            and st
        ):
            check(
                first_out >= st["loop_start"]["min"],
                f"{name}: first_output_done is before loop_start",
            )
    else:
        check(
            "first_output_done" in a and first_out is None,
            f"{name}: first_output_done should be null with no output: {first_out!r}",
        )


def main():
    exe, template, mpiexec = sys.argv[1:4]
    numproc = "-np"
    preflags = []
    reader = None
    for a in sys.argv[4:]:
        if a.startswith("--reader="):
            reader = a.split("=", 1)[1]
        elif a.startswith("--mpiexec-numproc-flag="):
            numproc = a.split("=", 1)[1]
        elif a.startswith("--mpiexec-preflag="):
            preflags.append(a.split("=", 1)[1])
        elif a.startswith("--mpiexec-preflags="):
            preflags += shlex.split(a.split("=", 1)[1])
        else:
            sys.exit(f"unknown argument: {a}")
    launch = [mpiexec, numproc, "2", *preflags]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        meta, summary, t0, t1 = run(exe, template, launch, tmp, "output")
        st = check_startup("output", meta, t0, t1)
        check_after_loop("output", summary, st, expect_output=True)
        # Every step a burn-in step: the loop runs, nothing is written.
        meta, summary, t0, t1 = run(
            exe, template, launch, tmp, "no_output", burn_in_steps=20
        )
        st = check_startup("no_output", meta, t0, t1)
        check_after_loop("no_output", summary, st, expect_output=False)
        if reader:
            # The reader's record has no schema_version of its own.
            meta, t0, t1 = run_reader(exe, reader, template, launch, tmp)
            check_startup("reader", meta, t0, t1, schema=False)
    if failures:
        sys.exit("FAIL:\n  " + "\n  ".join(failures))
    print(
        "ok: start-up marks in metadata.json and summary.json"
        + (", and in the reader's metadata.json" if reader else "")
    )


if __name__ == "__main__":
    main()
