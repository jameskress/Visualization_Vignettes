#
# Visualization Vignettes
#
# test_suite.py
#
# Regression and performance driver for the ParaView and VisIt vignettes.
#
# WHAT CHANGED AND WHY
#
#   The suite can now fail. check_failure() used to read only
#   text_comparison_results.json, so image comparison ran, wrote its verdict
#   to disk, and was then ignored by the one function that sets the exit
#   code. A vignette could render a black frame and CI stayed green. Image
#   results, numeric results, and the subprocess exit code are all gates now.
#
#   Blessing is explicit. Baselines used to be created automatically from the
#   current output immediately before comparing against them, so a first run
#   always passed and a deleted baseline silently re-blessed itself. Baseline
#   creation now happens only under --bless; a missing baseline is a failure.
#
#   Numeric CSV extracts are a gate. A vignette declares a CSV with
#   ctx.add_numeric_extract(); the harness compares it against the blessed
#   copy cell by cell with verify.compare_csv and a per-file tolerance. That
#   is how ex12 in both suites regression-tests numbers rather than pixels.
#
#   Rank count is a parameter. --ranks/--nodes flow through to run_tests.py
#   and from there to mpirun/srun for ParaView and to OpenComputeEngine for
#   VisIt.
#
#   The performance history is opt-out. performance_metrics_<machine>.json is
#   committed to git, so an experimental or debugging run used to leave a
#   permanent mark on a record other people read. --no-metrics (alias
#   --ephemeral) runs every test and every comparison exactly as usual but
#   appends nothing, and Testing/manage_metrics.py prunes records that are
#   already there.
#
#   Every record now carries a run_id shared by all vignettes in one
#   invocation, so a single suite run can be identified -- and removed -- as
#   a unit. Older records have no run_id and are untouched by its addition.
#
# BACKWARDS COMPATIBILITY
#
#   Every result filename, status spelling, and JSON layout the old harness
#   produced is preserved. Existing known_good_value.txt baselines are still
#   compared exactly as before. Numeric comparison of the structured results
#   JSON is additive: a vignette without one is not penalised for it.
#
# Author: James Kress, <james@jameskress.com>
#
import argparse
import atexit
import contextlib
import datetime
import glob
import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

import pandas as pd

import drift
from node_telemetry import host_platform
import verify
from metrics import child_rusage_snapshot, detect_significant_changes, gather_metrics
from plot_metrics import generate_individual_graphs
from run_tests import RUN_RESULT_FILENAME, SUITE_RESULTS_FILES  # noqa: E402
from run_tests import insitu_threads  # noqa: E402
from run_tests import LAUNCHER_NOTE_ENV, LAUNCHER_OVER, LAUNCHER_RUNNING  # noqa: E402
from run_tests import read_run_result as _read_run_result_file  # noqa: E402
import storage_probe  # noqa: E402
import vignette_common  # noqa: E402


# Result artifacts written inside each vignette's Testing/ directory.
IMAGE_RESULTS_FILENAME = "image_comparison_results.json"
TEXT_RESULTS_FILENAME = "text_comparison_results.json"
NUMERIC_RESULTS_FILENAME = "results_comparison.json"
CSV_RESULTS_FILENAME = "csv_comparison_results.json"
# Which baselines the comparisons beside it used: {"baseline_ref": REF or
# null}. Written by the run that writes them, so a report that gathers a
# vignette's comparisons from an earlier run still names their source.
BASELINE_SOURCE_FILENAME = "baseline_source.json"


# ---------------------------------------------------------------------------
# Launching
# ---------------------------------------------------------------------------
def build_run_command(test_dir, args):
    """Assemble the run_tests.py invocation for one vignette."""
    run_tests_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "run_tests.py"
    )

    python_exec = shutil.which("python") or shutil.which("python3") or sys.executable
    # On Windows the PATH python is the system one unless a venv is
    # activated, which a non-interactive SSH session does not do, and without
    # psutil run_tests.py records no CPU or memory at all (render-01, 30 Nov
    # 2026). The interpreter running this file has the suite's packages.
    if sys.platform == "win32":
        python_exec = sys.executable
    cmd = [python_exec]
    # Started with -E, because PYTHONPATH belongs to ParaView's Python: the
    # child starts in the same shell.
    if sys.flags.ignore_environment:
        cmd.append("-E")
    cmd += [
        run_tests_path,
        test_dir,
        "--tool",
        # run_tests.py knows the in situ suite as "insitu" only.
        "insitu" if is_insitu(args.test_type) else args.test_type,
        "--ranks",
        str(args.ranks),
        "--nodes",
        str(args.nodes),
        "--launcher",
        args.launcher,
        "--machine",
        args.machine,
        "--partition",
        args.partition,
        "--walltime",
        args.walltime,
        "--timeout",
        str(args.timeout),
    ]
    if args.threads:
        cmd += ["--threads", str(args.threads)]
    if args.account:
        cmd += ["--account", args.account]
    if args.data_dir:
        # Absolute: a staged run starts in the stage, not here.
        cmd += ["--data-dir", os.path.abspath(args.data_dir)]
    if args.image_width:
        cmd += ["--image-width", str(args.image_width)]
    if args.image_height:
        cmd += ["--image-height", str(args.image_height)]
    if args.timesteps:
        cmd += ["--timesteps", str(args.timesteps)]
    if not args.offscreen:
        cmd.append("--no-offscreen")
    if not args.write_metrics:
        cmd.append("--no-metrics")
    if args.verbose:
        cmd.append("--verbose")
    if is_insitu(args.test_type):
        # The validator judges each final image against this configuration's
        # per-machine baseline first, then the shared one, like the suite.
        cmd.append(
            "--vignette-arg=--baseline-machine=" + resolve_baseline_machine(args)
        )
    for extra in args.vignette_arg:
        # Attached with "=": a value that starts with "--" (--hw-accel) would
        # otherwise be read by run_tests.py's parser as an option of its own.
        cmd.append("--vignette-arg=" + extra)
    return cmd, run_tests_path


# Results this invocation judged but could not write (a full quota is also
# what stops a copy back). read_run_result answers from here first, so the
# exit status, the summary and the history still see the failure, never an
# older file (CodeRabbit on #267).
UNWRITTEN_RESULTS = {}
# The one verdict --generate-metrics reached for each vignette, and that of a
# run refused because a submitted job is still at work. A job can write its
# results at any moment: what is compared, blessed, reported and returned as
# the exit status must all rest on the same reading (CodeRabbit on #267).
JUDGED = {}
# Vignettes --submit was asked for and did not (surely) give to Slurm.
NOT_SUBMITTED = []
# Vignettes for which --bless recorded something. Any other is named at the
# end, whatever kept it from being blessed.
BLESSED = []
# Testing directory -> why this invocation does not run the vignette here. It
# holds for every pass of --repeat: a job that ends between two passes would
# otherwise have its note replaced by a later pass (pre-review of #267).
REFUSED_HERE = {}
# Set once squeue has failed every time it was asked: a suite of vignettes does
# not wait for it again.
SQUEUE_SILENT = []


def _say(text):
    """print, for the steps that must finish whatever happens: with stdout a
    pipe whose reader has gone, a print raises (pre-review of #267)."""
    with contextlib.suppress(OSError, ValueError):
        print(text, flush=True)


def write_run_result_file(testing_dir, payload):
    """Write run_tests.py's result file for a run the suite itself judged.

    Atomic: a write that fails leaves the old file whole, never a truncated
    one, and the payload is kept in UNWRITTEN_RESULTS. Never raises: one
    vignette's result must not stop the suite.
    """
    path = os.path.join(testing_dir, RUN_RESULT_FILENAME)
    part = None
    try:
        fd, part = tempfile.mkstemp(
            dir=testing_dir, prefix=RUN_RESULT_FILENAME + ".", suffix=COPY_SUFFIX
        )
        # The file object owns the descriptor from here, so it is closed
        # whatever fails next (CodeRabbit on #267).
        with os.fdopen(fd, "w") as handle:
            # mkstemp makes it owner-only: give it the mode open() would
            # have, so a shared clone's group can still read it.
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), 0o666 & ~_umask())
            json.dump(payload, handle, indent=4)
        os.replace(part, path)
        UNWRITTEN_RESULTS.pop(os.path.realpath(testing_dir), None)
        JUDGED.pop(os.path.realpath(testing_dir), None)
        return True
    except (OSError, TypeError, ValueError) as exc:
        if part is not None:
            with contextlib.suppress(OSError):
                os.remove(part)
        UNWRITTEN_RESULTS[os.path.realpath(testing_dir)] = dict(payload)
        JUDGED.pop(os.path.realpath(testing_dir), None)
        _say("  could not write {0}: {1}; the suite keeps it".format(path, exc))
        return False


def _read_umask():
    # The only way to read it is to set it: done once, at import, before
    # the suite starts any thread (/code-review of #267).
    mask = os.umask(0)
    os.umask(mask)
    return mask


_UMASK = _read_umask()


def _umask():
    return _UMASK


def forget_run_result(testing_dir):
    """Remove a vignette's previous result, on disk and held in memory, as
    its run starts (pre-review of #267). One that cannot be removed is left:
    the run's own result replaces it, or is held in memory if it cannot."""
    UNWRITTEN_RESULTS.pop(os.path.realpath(testing_dir), None)
    path = os.path.join(testing_dir, RUN_RESULT_FILENAME)
    with contextlib.suppress(OSError):
        os.remove(path)
    return _file_key(path)


def cannot_forget_result(testing_dir):
    """Remove or empty a vignette's previous result before its output changes;
    why not, or None. One left whole on disk would vouch for the new output
    in a later --generate-metrics --bless, when what this run found out is
    known to nobody (CodeRabbit on #267)."""
    if forget_run_result(testing_dir) is None:
        return None
    path = os.path.join(testing_dir, RUN_RESULT_FILENAME)
    try:
        # The file may be writable where its directory is not.
        with open(path, "w"):
            return None
    except OSError as exc:
        return (
            "the earlier {0} can be neither removed nor emptied, and would be "
            "read as this run's: {1}".format(path, exc)
        )


def _file_key(path):
    """(inode, size, mtime_ns) of a file, or None when there is none."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def forget_comparisons(testing_dir, keep_images=False):
    """Remove the comparison files an earlier run left. keep_images: leave
    the image results, which the next step rewrites in any case."""
    names = [
        NUMERIC_RESULTS_FILENAME,
        CSV_RESULTS_FILENAME,
        TEXT_RESULTS_FILENAME,
        BASELINE_SOURCE_FILENAME,
    ]
    if not keep_images:
        names.append(IMAGE_RESULTS_FILENAME)
    for name in names:
        with contextlib.suppress(OSError):
            os.remove(os.path.join(testing_dir, name))


def _saved_result(testing_dir):
    """What the last run or submission left, as it was written."""
    kept = UNWRITTEN_RESULTS.get(os.path.realpath(testing_dir))
    return dict(kept) if kept is not None else _read_run_result_file(testing_dir)


def read_run_result(testing_dir):
    """This invocation's result for the vignette: the one it has judged, else
    the one it could not write, else run_tests.py's file (None when there is
    none), or what a submitted job has left since."""
    real = os.path.realpath(testing_dir)
    if real in JUDGED:
        return dict(JUDGED[real]) if JUDGED[real] is not None else None
    result = _saved_result(testing_dir)
    if isinstance(result, dict) and result.get("submitted_job"):
        return _submitted_result(testing_dir, result)
    return result


def _vignette_results(testing_dir):
    """The results files the vignette itself wrote. Raises if the directory
    cannot be listed."""
    return [
        os.path.join(testing_dir, name)
        for name in sorted(os.listdir(testing_dir))
        if name.endswith(RESULTS_SUFFIX) and name not in SUITE_RESULTS_FILES
    ]


def _submitted_result(testing_dir, submitted):
    """The result of a vignette that --submit gave to Slurm. The job writes no
    run_result.json; what it leaves is the vignette's own results file, the
    last thing it writes, which says how the vignette ended. An earlier run's
    were set aside before the submission (_set_aside), so until there is one
    the job has not finished (CodeRabbit on #267)."""
    result = dict(submitted, succeeded=False)
    try:
        paths = _vignette_results(testing_dir)
    except OSError:
        paths = []  # nothing to judge the job by yet
    for path in paths:
        try:
            with open(path) as handle:
                document = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(document, dict):
            continue
        status = document.get("status", "unknown")
        result["vignette_status"] = status
        result["succeeded"] = status in ("ok", "skipped")
        if status == "skipped":
            result["skipped"] = True
            result["skip_reason"] = document.get("message") or "no reason given"
        elif status != "ok":
            result["error"] = document.get("message") or "vignette reported " + status
        return result
    result["job_pending"] = True
    result["suite_error"] = (
        "Slurm job {0} has left no results since it was submitted: it has not "
        "finished, or it failed".format(submitted["submitted_job"])
    )
    return result


JOB_NUMBER_UNKNOWN = "(number not recorded)"
JOB_UNCLEAR = "(sbatch gave no clear answer)"
SQUEUE_TRIES = 3
SQUEUE_PAUSE = 5  # seconds between them
# What sacct may still say of a job that has left the queue.
SACCT_NOT_ENDED = ("RUNNING", "COMPLETING", "PENDING", "REQUEUED", "SUSPENDED")
SBATCH_TIMEOUT = 300  # seconds; past it, Slurm may still have the job


def _still_at_work(job_id):
    """Why the job must be taken to be waiting, running or ending; "" when it
    has ended; None when there is nobody to ask (no squeue on this machine, or
    no number to ask for). A squeue that fails is no sign of an end."""
    if not str(job_id).isdigit():
        return None
    # The user's own filters (SQUEUE_STATES, SQUEUE_PARTITION) could hide it.
    env = {k: v for k, v in os.environ.items() if not k.startswith("SQUEUE_")}
    for attempt in range(0 if SQUEUE_SILENT else SQUEUE_TRIES):
        if attempt:
            time.sleep(SQUEUE_PAUSE)
        try:
            done = subprocess.run(
                ["squeue", "--noheader", "--format=%T", "--jobs={0}".format(job_id)],
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )
        except FileNotFoundError:
            return None
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return (
                "Slurm job {0} is still in the queue".format(job_id)
                if done.stdout.strip()
                else ""
            )
        # Slurm forgets a job some minutes after its end.
        if "invalid job id" in done.stderr.lower():
            return ""
    SQUEUE_SILENT.append(job_id)
    return (
        "squeue fails, so nothing says whether Slurm job {0} has ended; try again "
        "when it answers".format(job_id)
    )


def _how_it_ended(job_id):
    """The state Slurm's accounting gives a job that has left the queue, such
    as COMPLETED, FAILED or TIMEOUT; "" when it does not say (yet); None where
    there is no accounting, or no number to ask for."""
    if not str(job_id).isdigit():
        return None
    # As for squeue: the user's own settings could change the answer.
    env = {k: v for k, v in os.environ.items() if not k.startswith("SACCT_")}
    command = ["sacct", "--allocations", "--noheader", "--parsable2"]
    command += ["--format=State", "--jobs={0}".format(job_id)]
    for attempt in range(SQUEUE_TRIES):
        if attempt:
            time.sleep(SQUEUE_PAUSE)
        try:
            done = subprocess.run(
                command, capture_output=True, text=True, timeout=60, env=env
            )
        except FileNotFoundError:
            return None
        except subprocess.TimeoutExpired:
            break  # a minute is enough for each vignette
        except OSError:
            continue
        if "accounting storage is disabled" in done.stderr.lower():
            return None
        # None on Shaheen for up to a minute after the end of a job.
        words = done.stdout.split()  # "CANCELLED by 1234"
        if done.returncode == 0 and words and words[0] not in SACCT_NOT_ENDED:
            return words[0]
    return ""


def _checked_end(testing_dir, result):
    """The result of a submitted job that left good ones, with what Slurm says
    of its end: like a local run, it may have crashed or run out of time after
    it wrote them (CodeRabbit on #304)."""
    job = result["submitted_job"]
    state = _how_it_ended(job)
    if state is None:
        print(
            "  no Slurm accounting, or no job number, to ask by: how job {0} "
            "ended is not checked, only what it wrote".format(job)
        )
    elif not state:
        why = (
            "sacct does not say yet how Slurm job {0} ended; try again in a "
            "minute, or submit the vignette again if it never does".format(job)
        )
        return dict(result, succeeded=False, job_pending=True, suite_error=why)
    elif state != "COMPLETED":
        suite = os.path.basename(os.path.dirname(os.path.dirname(testing_dir)))
        # VisIt's exit code says nothing (run_tests.VISIT_LAUNCHER_EXIT_CODE).
        if state != "FAILED" or suite != suite_directory_name("VisIt"):
            why = "Slurm job {0} ended as {1}, after it wrote its results"
            why = why.format(job, state)
            return dict(result, succeeded=False, skipped=False, error=why)
    return result


def judge_saved_run(testing_dir):
    """Read a vignette's saved verdict once, for this whole invocation."""
    real = os.path.realpath(testing_dir)
    JUDGED.pop(real, None)
    saved = _saved_result(testing_dir)
    # Asked before the results are read: a job that has gone by then can
    # change nothing after.
    submitted = isinstance(saved, dict) and saved.get("submitted_job")
    active = _still_at_work(saved["submitted_job"]) if submitted else ""
    result = read_run_result(testing_dir)
    if active and result is not None and not result.get("job_pending"):
        # It has written results and may write more (a requeued job, or a
        # script that runs the vignette again).
        result = dict(saved, succeeded=False, job_pending=True, suite_error=active)
    elif submitted and result is not None and result.get("succeeded"):
        result = _checked_end(real, result)
    JUDGED[real] = result
    return result


ASIDE = ".before-job"


def _earlier_output(testing_dir):
    """What an earlier run left that the suite judges a vignette by: output/,
    the results files and the logs. Raises if it cannot be listed."""
    # Of an output/ that is a link, the directory it leads to: the link stays.
    output = os.path.realpath(os.path.join(os.path.dirname(testing_dir), "output"))
    logs = [os.path.join(testing_dir, name) for name in ("output.log", "error.log")]
    return [
        path
        for path in [output] + _vignette_results(testing_dir) + logs
        if os.path.lexists(path)
    ]


def _remove(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


def _set_aside(paths, moved):
    """Move an earlier run's output out of a job's way, noting each path in
    `moved` first, so that a stop at any point can be undone. The job would
    count the old files as there already (ParaView's ex12, pre-review of #304),
    and what it does not write again would be judged as its own. Not deleted
    yet: Slurm may refuse the job."""
    for path in paths:
        _remove(path + ASIDE)  # left by a submission that was stopped
        is_dir = os.path.isdir(path)
        moved.append(path)
        os.rename(path, path + ASIDE)
        if is_dir:
            os.mkdir(path)
            shutil.copymode(path + ASIDE, path)  # a clone shared by a group


def _put_back(moved):
    """Undo _set_aside: there is no job."""
    for path in moved:
        if not os.path.lexists(path + ASIDE):
            continue  # stopped before it was moved
        try:
            with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                os.rmdir(path)
            os.rename(path + ASIDE, path)
        except OSError as exc:
            print("  an earlier run's {0} is now {0}{1}: {2}".format(path, ASIDE, exc))


def job_in_the_way(testing_dir):
    """Why the vignette must not run or be submitted again, or None. A job
    submitted earlier writes into the same checkout: its output would pass for
    the new run's, and its results for the new job's (CodeRabbit on #267)."""
    saved = _saved_result(testing_dir)
    if saved is None:
        note = os.path.join(testing_dir, RUN_RESULT_FILENAME)
        try:
            with open(note) as handle:
                saved = json.load(handle)
        except (FileNotFoundError, ValueError):
            pass  # none, or a local run's cut short: a note is written whole
        except OSError as exc:
            return (
                "{0} may be a submitted job's note, but cannot be read ({1}); make "
                "it readable, or remove it if no job is at work".format(note, exc)
            )
    if not isinstance(saved, dict) or not saved.get("submitted_job"):
        return None
    job = saved["submitted_job"]
    active = _still_at_work(job)
    if active:
        return (
            "{0}. It was submitted earlier and writes into this checkout; "
            "collect it with --generate-metrics once it has ended, or cancel "
            "it. To give up a job that is gone, remove {1}".format(
                active, os.path.join(testing_dir, RUN_RESULT_FILENAME)
            )
        )
    if active is None and _submitted_result(testing_dir, saved).get("job_pending"):
        return (
            "Slurm job {0}, submitted earlier, has left no results, and nothing "
            "here can say whether it is still in the queue; if it has ended, or "
            "never started, remove {1}".format(
                job, os.path.join(testing_dir, RUN_RESULT_FILENAME)
            )
        )
    return None


# Seconds a stopped vignette's processes get to exit. An in situ run's
# run_tests.py needs run_tests.GROUP_STOP_GRACE of them to stop its ranks.
STOP_GRACE = 10
KILL_WAIT = 5  # seconds SIGKILLed processes get to be gone
# Set on the exception that stopped a run when it had to be SIGKILLed: its
# processes (or srun's ranks, outside its group) may still change its files,
# so staged_run keeps the stage rather than copying back (CodeRabbit and
# pre-review of #267).
LEFT_RUNNING = "vv_processes_left_running"


def _signal_group(pgid, signum):
    """os.killpg, for a child's own process group only.

    killpg(1, sig) is kill(-1, sig): it signals every process the user owns,
    and killpg(0, sig) the suite's own group. Neither is ever a child's
    group, so both are refused before anything is sent (28 Dec 2026: a test
    with a fake child of pid 1 logged its user out of the desktop).
    """
    if not isinstance(pgid, int) or pgid <= 1 or pgid == os.getpgrp():
        raise ValueError("not a child's process group: {0!r}".format(pgid))
    os.killpg(pgid, signum)


def _group_members(pgid):
    """For each process of the group in /proc, whether it has ended and only
    waits to be collected. None are found where there is no /proc."""
    ended = []
    with contextlib.suppress(OSError):
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            with contextlib.suppress(OSError, ValueError, IndexError):
                with open("/proc/{0}/stat".format(name), errors="replace") as handle:
                    # After the name, which may hold anything: state ppid pgrp,
                    # and as the 18th the threads. A process whose first thread
                    # has gone reads Z too while its others still work.
                    fields = handle.read().rpartition(")")[2].split()
                if int(fields[2]) == pgid:
                    ended.append(fields[0] in ("Z", "X") and int(fields[17]) <= 1)
    return ended


def _only_zombies(pgid):
    """Whether every process of the group has ended. In a container whose first
    process collects nothing they stay for ever, but they write nothing."""
    for _ in range(2):  # a child started during one look is there in the next
        ended = _group_members(pgid)
        if not ended or not all(ended):
            return False
    return True


def _group_gone(pgid, seconds, process, hurry=None):
    """True once no process of the group is left, polling for `seconds`, or
    until hurry() says not to wait longer."""
    deadline = time.time() + seconds
    while True:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=0.1)
        try:
            _signal_group(pgid, 0)
        except OSError:
            return True
        if _only_zombies(pgid):
            return True
        if time.time() >= deadline or (hurry is not None and hurry()):
            return False
        if process.returncode is not None:
            time.sleep(0.05)  # the leader is reaped, so its wait returns at once


def stop_process_group(process, grace=None, hurry=None):
    """SIGTERM a child's whole process group, then SIGKILL what is left; at
    once when hurry(), a second Ctrl-C, says so.

    True only when the group ended on SIGTERM. False when it needed SIGKILL,
    after which something may still be there: a process stuck in kernel I/O,
    or ranks outside the group (see _ranks_may_still_write).
    """
    import signal

    if not hasattr(os, "killpg"):  # Windows: no process groups to signal
        process.kill()
        process.wait()
        return True
    # The leader (run_tests.py) can exit at once while srun or pvbatch are
    # still tearing down and writing; wait for the whole group, then kill
    # what is left (round 3 of the #267 review).
    with contextlib.suppress(OSError):
        _signal_group(process.pid, signal.SIGTERM)
    try:
        seconds = STOP_GRACE if grace is None else grace
        if _group_gone(process.pid, seconds, process, hurry):
            return True
    except BaseException:
        # A second Ctrl-C: do not wait longer, but leave nothing running.
        with contextlib.suppress(OSError):
            _signal_group(process.pid, signal.SIGKILL)
        raise
    with contextlib.suppress(OSError):
        _signal_group(process.pid, signal.SIGKILL)
    # The leader's wait reaps only the leader: poll the group itself.
    _group_gone(process.pid, KILL_WAIT, process, hurry)
    return False


UNSETTLED = "the suite was stopped before the run's processes were known to have ended"


def run_local_test(test_dir, args, run_dir=None, keep=None):
    """Run one vignette locally and return run_tests.py's recorded result.
    The arguments are _run_and_wait's."""
    import signal

    # An in situ run is not in run_tests.py's group: only run_tests.py can
    # stop it, and a second Ctrl-C would kill run_tests.py first and leave the
    # ranks running. The suite waits for it instead.
    # For the others a second Ctrl-C ends the wait: SIGKILL at once. Not a
    # second SIGTERM or SIGHUP: Slurm and the job's shell can each send one.
    with _one_stop_raises() as stops:
        return _run_and_wait(
            test_dir,
            args,
            run_dir,
            keep,
            lambda: signal.SIGINT in stops[1:] and not is_insitu(args.test_type),
        )


def _run_and_wait(test_dir, args, run_dir, keep, hurry):
    """run_local_test, inside its signal handling.

    run_dir: where to run it from, a copy of test_dir on the stage
    (--stage-dir); test_dir itself by default. Baselines are always read
    from test_dir, the checkout (pre-review of #267: --baseline-ref resolved
    the stage path against the repository and stopped the suite).

    keep: a list staged_run reads as it ends. From the launch until the run
    is known to have ended, it holds UNSETTLED, so a stop at any point in
    between keeps the stage; it is taken out only once nothing can still
    write, and what may still write is left in it (CodeRabbit on #267).

    hurry: stop_process_group's.
    """
    keep = [] if keep is None else keep
    run_dir = run_dir or test_dir
    cmd, run_tests_path = build_run_command(run_dir, args)
    # run_tests.py writes its result at the end: a run that never starts or
    # dies first (OOM killer, SIGKILL) must leave no result, not the last
    # run's (pre-review of #267). The stage's copy came from the checkout,
    # so it goes too. What the suite knows instead is written in its place.
    run_testing = os.path.join(run_dir, "Testing")
    # A result that could not be removed (a Testing/ this user cannot write)
    # is remembered, so it is never read as this run's (pre-review of #267).
    stale = forget_run_result(run_testing)

    if not os.path.exists(run_tests_path):
        print("run_tests.py not found at {0}".format(run_tests_path))
        # The suite's own verdict, not the runner's: a failure of the suite,
        # never GPU-exempt, blessed or recorded (CodeRabbit on #267).
        payload = {
            "succeeded": False,
            "returncode": 127,
            "error": "run_tests.py missing",
            "suite_error": "run_tests.py not found at {0}".format(run_tests_path),
            "timed_out": False,
        }
        write_run_result_file(run_testing, payload)
        return payload

    # The vignette reads its baselines too (the rank count they were blessed
    # at, the images it must produce), so under --baseline-ref point it at
    # the same tree the suite judges against.
    env = os.environ.copy()
    env.pop("VV_BASELINE_DIR", None)
    if run_dir == test_dir:
        # Only a staged run writes to the stage; an inherited value would
        # have the runner probe and label a directory this run does not
        # write to (CodeRabbit on #267).
        env.pop(STAGE_WRITE_ENV, None)
    if BASELINE_REF_ROOT is not None:
        env["VV_BASELINE_DIR"] = baseline_root(test_dir)
    # Its own process group, so that on SIGTERM or Ctrl-C the whole tree
    # (run_tests.py, pvbatch, srun) is stopped before output is copied back
    # from the stage, not only run_tests.py (re-review of #267). Staged, it
    # runs in the stage's top directory, so anything written to the working
    # directory (VisIt's visitlog.py) stays off the shared file system and
    # goes with the stage.
    cwd = None
    if run_dir != test_dir:
        cwd = os.path.dirname(os.path.dirname(run_dir))
    note = os.path.join(
        os.path.abspath(cwd or run_testing), RUN_RESULT_FILENAME + ".launcher"
    )
    with contextlib.suppress(OSError):  # no file reads as running too
        with open(note, "w") as handle:
            handle.write(LAUNCHER_RUNNING)
    env[LAUNCHER_NOTE_ENV] = note
    keep.append(UNSETTLED)
    # What may still be writing. Each entry goes in before the step that
    # rules it out, so a stop at any moment finds it here.
    process, left, ranks = None, [], None
    staged = run_dir != test_dir
    try:
        # Stops are held while it starts: one that landed inside Popen left
        # the child running with nothing to stop it by (pre-review of #267).
        with _stops_held():
            process = subprocess.Popen(
                cmd, env=env, cwd=cwd, start_new_session=hasattr(os, "killpg")
            )
        process.wait()
        ended = time.time()
        payload = _runners_verdict(run_testing, process.returncode, stale)
        # run_tests.py has exited; what it started may not have (it returns
        # on a setup error without stopping its child). Whatever is left of
        # the group is stopped (pre-review of #267: an exited runner is not
        # an ended run).
        if hasattr(os, "killpg") and not _group_gone(process.pid, 0, process):
            left.append(NEEDED_SIGKILL)
            if stop_process_group(process):
                left.remove(NEEDED_SIGKILL)
        ranks = _ranks_may_still_write(args, note, RANKS_END_WAIT if staged else None)
        if ranks:
            left.append(ranks)
    except BaseException as exc:
        if process is not None:  # else nothing was started
            try:
                stopped = stop_process_group(process, hurry=hurry)
                if ranks is None:  # not asked, or cut short while asking
                    ranks = _ranks_may_still_write(
                        args, note, RANKS_STOP_WAIT if staged else None
                    )
                # On its own: a stop can land between the answer above, or the
                # one after a run that ended, and its entry here.
                if ranks and ranks not in left:
                    left.append(ranks)
            except BaseException as again:
                _mark_left_running(
                    again, "the suite was stopped while it was stopping the run"
                )
                raise
            if not stopped and NEEDED_SIGKILL not in left:
                left.append(NEEDED_SIGKILL)
        if left:
            why = "the run (group {0}) was stopped, but ".format(process.pid)
            _mark_left_running(exc, why + " and ".join(left))
        else:
            keep.remove(UNSETTLED)
        raise
    finally:
        with contextlib.suppress(OSError):
            os.remove(note)
    # When the run ended, for the caller's clock: stopping what it left
    # behind is not the vignette's time (pre-review of #267).
    payload["runner_ended_at"] = ended
    if left:
        payload["processes_left_running"] = "{0}, but {1}".format(
            "the run timed out" if payload.get("timed_out") else "run_tests.py exited",
            " and ".join(left),
        )
        keep.append(payload["processes_left_running"])
    keep.remove(UNSETTLED)
    return payload


NEEDED_SIGKILL = "its processes had to be killed with SIGKILL"
RANKS_OUTSIDE = (
    "nothing shows that the ranks its launcher (srun or mpirun) started have "
    "ended; they are outside its process group and may still be writing"
)


def _ranks_may_still_write(args, note, wait):
    """Why ranks outside the runner's group may outlive the run, or "". They
    end with their launcher, but only one that ended by itself waited for
    them, and only the runner saw how it ended: without its word they may
    (pre-review of #267: each list of the ways a launcher can be cut off
    missed one). Nor is its word enough: it does not see a signal sent to
    mpirun alone, nor how the mpirun or srun that VisIt starts for its engine
    ended. So no process of the run may be left either; those that are ending
    get `wait` seconds. With `wait` None (not staged: nothing is moved or
    removed after the run) only the launcher's word is asked."""
    if not ranks_outside_group(args):
        return ""
    try:
        with open(note) as handle:
            if handle.read() != LAUNCHER_OVER:
                return RANKS_OUTSIDE
    except (OSError, ValueError):
        return RANKS_OUTSIDE
    if wait is None:
        return ""
    deadline = time.time() + wait
    while True:
        found = _processes_of_run(note)
        if not found:
            return ""
        if time.time() >= deadline:
            return "these processes of the run are still there: " + "; ".join(
                "{0} ({1})".format(pid, name) for pid, name in sorted(found.items())
            )
        time.sleep(0.2)  # each look reads every process of the node


# After a run that ended, nothing is timed any more, and a VisIt engine told to
# close may still be going when visit has returned: a run that passed must not
# fail over it. When the suite is being stopped, the job's kill is near.
RANKS_END_WAIT = 60.0
RANKS_STOP_WAIT = 2.0


# Session helpers that a GUI library may start and leave behind (VisIt under
# Xvfb where there is no session bus). They write nothing in the run's
# directory, and never end by themselves.
NOT_WRITERS = ("dbus-daemon", "dbus-launch")
# What that bus starts in its turn (at-spi-bus-launcher, for one): it sets
# these for them (D-Bus specification, message bus starting services), and they
# too outlive the run. A desktop terminal can be started this way itself, so a
# value the suite has too says nothing.
BUS_STARTED = (b"DBUS_STARTER_ADDRESS=", b"DBUS_STARTER_BUS_TYPE=")


def _processes_of_run(note):
    """{pid: name} of this user's processes on this node that the run started:
    they inherited the path of its launcher note, which no other staged run
    has. It cannot see one started with a cleaned environment, or one whose
    environment this user may not read; for those the launcher's word stands
    alone, as it does where there is no /proc (Windows, macOS)."""
    wanted = os.fsencode("{0}={1}".format(LAUNCHER_NOTE_ENV, note))
    ours = {
        os.fsencode("{0}={1}".format(key, value)) for key, value in os.environ.items()
    }
    found = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            with open("/proc/{0}/environ".format(name), "rb") as handle:
                entries = handle.read().split(b"\0")
            if wanted not in entries:
                continue
            if any(e.startswith(BUS_STARTED) and e not in ours for e in entries):
                continue
            with open("/proc/{0}/comm".format(name), errors="replace") as handle:
                comm = handle.read().strip()
            if comm not in NOT_WRITERS:
                found[int(name)] = comm
        except OSError:  # it has ended, or it is another user's
            pass
    return found


def _mark_left_running(exc, why):
    """Say on the exception that stopped a run what may still be writing."""
    with contextlib.suppress(AttributeError, TypeError):
        setattr(exc, LEFT_RUNNING, why)


def _runners_verdict(testing_dir, returncode, stale):
    """The result run_tests.py wrote for this run, or the suite's own when it
    wrote none or its exit code contradicts it. `stale` is the key of an old
    result that could not be removed before the run."""
    payload = _read_run_result_file(testing_dir)
    if (
        stale is not None
        and _file_key(os.path.join(testing_dir, RUN_RESULT_FILENAME)) == stale
    ):
        payload = None  # the old file, untouched by this run
    if not isinstance(payload, dict):
        # run_tests.py always writes this file; its absence means the launch
        # itself failed in a way that must not be silently swallowed.
        # Without its verdict nothing says the run worked, whatever the exit
        # code: a failure of the suite, never GPU-exempt, blessed or recorded
        # (CodeRabbit on #267). The exit code stays for diagnosis.
        payload = {
            "succeeded": False,
            "returncode": returncode,
            "timed_out": False,
            "error": "run_tests.py wrote no {0}".format(RUN_RESULT_FILENAME),
            "suite_error": "run_tests.py exited {0} without writing {1}".format(
                returncode, RUN_RESULT_FILENAME
            ),
        }
        write_run_result_file(testing_dir, payload)
    elif payload.get("succeeded") and returncode != 0:
        # It exits 0 for a success. Anything else: it died after writing the
        # file, so the file is not its last word (pre-review of #267).
        payload["succeeded"] = False
        payload["suite_error"] = "run_tests.py wrote a success but exited {0}".format(
            returncode
        )
        write_run_result_file(testing_dir, payload)
    return payload


# What sbatch says when there is certainly no job: the controller answered and
# refused it, or the script never left this machine. Any other failure, such as
# "Socket timed out on send/recv operation", can come after the controller has
# queued the job (pre-review of #267).
SBATCH_FAILED = re.compile(r"batch job submission failed:(.*)", re.IGNORECASE)
SBATCH_REFUSED = re.compile(
    r"invalid|violates|not available|not permitted|denied|limit|exceed|required"
    r"|more processors|too many|not supported|disabled|duplicate",
    re.IGNORECASE,
)
SBATCH_NEVER_SENT = re.compile(
    r"unable to open file|does not look like a batch script|DOS line breaks"
    r"|invalid .*specif"
    r"|(unrecognized|invalid|unknown) option",
    re.IGNORECASE,
)


def _surely_refused(stderr):
    """Judged by sbatch's own verdict where there is one: a plugin's warning
    about an unknown option can stand before a time-out."""
    verdicts = SBATCH_FAILED.findall(stderr)
    if verdicts:
        return all(SBATCH_REFUSED.search(verdict) for verdict in verdicts)
    return SBATCH_NEVER_SENT.search(stderr) is not None


def submit_cluster_test(test_dir, cluster_script):
    """Submit the vignette to Slurm.

    Returns the job id when sbatch accepted it. Submission is asynchronous:
    the comparison stages are skipped for submitted jobs, because comparing
    output that the job has not written yet produces a meaningless verdict.
    Collect results afterwards with --generate-metrics.
    """
    cluster_script_path = os.path.join(test_dir, cluster_script)
    if not os.path.exists(cluster_script_path):
        print("No {0} found in {1}".format(cluster_script, test_dir))
        return None

    try:
        completed = subprocess.run(
            # By its name: sbatch looks for it from cwd, and the suite's own
            # path to it ("../ParaView_Vignettes/...") is not from there.
            ["sbatch", cluster_script],
            cwd=test_dir,
            capture_output=True,
            text=True,
            timeout=SBATCH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        print("sbatch did not answer within {0} s".format(SBATCH_TIMEOUT))
        return JOB_UNCLEAR
    except OSError as exc:  # no sbatch on this machine
        print("sbatch could not be started: {0}".format(exc))
        return None
    if completed.returncode != 0:
        print(
            "sbatch failed for {0}: {1}".format(cluster_script_path, completed.stderr)
        )
        if not _surely_refused(completed.stderr):
            return JOB_UNCLEAR
        return None

    print(completed.stdout.strip())
    # Only a number that squeue here can be asked about: not one from a site's
    # own message, nor that of a job "on cluster x" (/code-review of #267).
    match = re.search(r"^Submitted batch job (\d+)\s*$", completed.stdout, re.MULTILINE)
    # Accepted, so it will run, whatever sbatch printed.
    return match.group(1) if match else JOB_NUMBER_UNKNOWN


# ---------------------------------------------------------------------------
# Discovery helpers
# ---------------------------------------------------------------------------
# A vignette directory is exNN_<name>. Matching on a bare "ex" prefix also
# swept up unrelated directories -- ParaView_Vignettes/extracts/ among them --
# and tried to run them as tests.
VIGNETTE_DIR_RE = re.compile(r"^ex(\d+)_")


# The in situ suite (#184): gray-scott vignettes are gsNN_<name>. The C++
# adapter tests beside them (is00_, is01_) run under ctest, not this suite.
INSITU_DIR_RE = re.compile(r"^gs(\d+)_")
INSITU_TEST_TYPES = ("insitu", "in_situ")


def is_insitu(test_type):
    """True for the in situ suite, however --test_type spells it."""
    return str(test_type or "").lower() in INSITU_TEST_TYPES


def suite_directory_name(test_type):
    """The directory a suite's vignettes live in."""
    if is_insitu(test_type):
        return "In_Situ_Vignettes"
    return test_type + "_Vignettes"


def discover_vignettes(suite_dir, test_type):
    """The suite's vignette directories, in number order."""
    pattern = INSITU_DIR_RE if is_insitu(test_type) else VIGNETTE_DIR_RE
    names = [
        name
        for name in os.listdir(suite_dir)
        if pattern.match(name) and os.path.isdir(os.path.join(suite_dir, name))
    ]
    return sorted(names, key=extract_example_number)


def extract_example_number(dir_name):
    """Numeric part of a vignette directory name, for correct ordering."""
    match = VIGNETTE_DIR_RE.match(dir_name) or INSITU_DIR_RE.match(dir_name)
    if match:
        return int(match.group(1))
    return float("inf")


RESULTS_SUFFIX = "_results.json"


def vignette_script_name(test_dir):
    """The stem a vignette gives its own results JSON.

    A vignette names that file after its VIGNETTE constant, and in all 26
    vignettes VIGNETTE is the *directory* name -- not the script filename.
    The two differ in exactly one place, ParaView_Vignettes/ex00_pvQuery/,
    whose script is ex00_pvConeStat.py. Deriving the name from the filename
    there pointed the numeric gate at ex00_pvConeStat_results.json, which no
    vignette ever writes: compare_numeric_results() saw neither a produced
    file nor a baseline, took that to mean "this vignette emits no structured
    results", and returned None. bless_numeric_baseline() recorded nothing
    for the same reason. The gate was silently dead for that vignette, and
    would be for any future vignette whose script is not named after its
    directory.

    Resolution order, strongest evidence first:

      1. a results JSON that actually exists, in Testing/ or in
         Testing/Baseline/ -- the vignette's own answer to the question
      2. the directory name, which is the convention every vignette follows
      3. the script filename, the old behaviour, kept as a last resort
    """
    dir_name = os.path.basename(os.path.normpath(test_dir))
    testing_dir = os.path.join(test_dir, "Testing")

    for folder in (testing_dir, os.path.join(testing_dir, "Baseline")):
        try:
            found = sorted(
                name for name in os.listdir(folder) if name.endswith(RESULTS_SUFFIX)
            )
        except OSError:
            continue
        if dir_name + RESULTS_SUFFIX in found:
            return dir_name
        if found:
            return found[0][: -len(RESULTS_SUFFIX)]

    if os.path.isfile(os.path.join(test_dir, dir_name + ".py")):
        return dir_name

    candidates = [
        name[:-3]
        for name in sorted(os.listdir(test_dir))
        if name.endswith(".py")
        and not name.endswith(("_make_state.py", "_validate.py", "_common.py"))
        and not name.startswith(("make_", "run_", "conftest"))
    ]
    return dir_name if not candidates else candidates[0]


# ---------------------------------------------------------------------------
# Performance logging
# ---------------------------------------------------------------------------
def new_run_id():
    """An identifier shared by every record one suite invocation writes.

    Timestamp first so the ids sort chronologically, with a short random
    suffix so two runs started in the same second on different nodes -- which
    is exactly what a scaling sweep does -- cannot collide.
    """
    stamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    return "{0}-{1}".format(stamp, uuid.uuid4().hex[:6])


def log_performance(
    test_name,
    metrics,
    output_dir,
    args_machine_name,
    paraview_version=None,
    visit_version=None,
    run_id=None,
):
    """Append this run's metrics to the machine-specific history file.

    Callers suppress this entirely under --no-metrics; it is never called
    with a flag that makes it a no-op, because a function that silently does
    nothing is harder to reason about than one that is not called.
    """
    machine_info = platform.uname()

    machine_details = {
        "system": machine_info.system,
        "node": machine_info.node,
        "release": machine_info.release,
        "version": machine_info.version,
        "machine": machine_info.machine,
        "processor": machine_info.processor,
        "paraview_version": paraview_version,
        "visit_version": visit_version,
    }
    machine_details.update(host_hardware())

    metrics = dict(metrics)
    metrics["machine_info"] = machine_details
    host = machine_info.node.lower()
    if (metrics.get("build") or {}).get("tool") == "insitu" and (
        args_machine_name or host
    ).lower() not in (host, host.split(".", 1)[0]):
        # The record is published and the host name is not needed: the
        # configuration names the machine. (When the configuration is the host
        # name, check_submission.py needs it to refuse the record.)
        machine_details["node"] = None
    if run_id:
        metrics["run_id"] = run_id

    timestamp = datetime.datetime.now().isoformat()

    testing_dir = os.path.join(output_dir, "Testing")
    os.makedirs(testing_dir, exist_ok=True)

    machine_name = args_machine_name if args_machine_name else platform.uname().node
    log_file = os.path.join(
        testing_dir, "performance_metrics_{0}.json".format(machine_name)
    )

    data = {}
    if os.path.exists(log_file):
        try:
            with open(log_file, "r") as handle:
                data = json.load(handle)
        except ValueError:
            print(
                "Warning: {0} is not valid JSON; starting a new history.".format(
                    log_file
                )
            )
            data = {}

    data[timestamp] = metrics

    # Write through a temporary file and rename. The original seeked to 0 and
    # rewrote in place without truncating, which corrupts the document the
    # first time the new content is shorter than the old.
    #
    # The trailing newline matches the 112 history files already committed.
    # Without it every append rewrites the last line as "\ No newline at end
    # of file" and the diff is noise on top of the one added record.
    APPENDED_HISTORIES[os.path.realpath(log_file)] = timestamp
    temp_file = log_file + ".tmp"
    with open(temp_file, "w") as handle:
        json.dump(data, handle, indent=4)
        handle.write("\n")
    os.replace(temp_file, log_file)


# ---------------------------------------------------------------------------
# Record context (schema 6): what produced a number, beside the number
#
# Each record now names the build and the baselines it ran against and the
# verdicts its comparisons reached, so the dashboard can show a pass/fail
# history and say which build a swing belongs to. None of it is a
# measurement. Paths are never recorded: on the clusters they are module
# paths, which stay out of the public repository, so a build is named by a
# hash of its executable's resolved path instead. Two records with the same
# id ran the same install.
# ---------------------------------------------------------------------------
_HOST_HARDWARE = None
# The history files this invocation appended to, so the summary judges
# drift on this run's records only, not on a vignette it did not run.
APPENDED_HISTORIES = {}  # history file -> timestamp of the record appended
# Under --repeat, the first pass each vignette failed in: testing dir ->
# (pass, passes). The summary reports that pass's gate files, not the last.
FAILED_PASSES = {}
# Testing directories this invocation set out to run (run_test). A selected
# vignette with no run_result.json failed to run; an unselected one simply
# was not part of this run.
SELECTED_THIS_RUN = set()
# True when this invocation runs vignettes here (not --submit, not
# --generate-metrics), even if it selected none: then any result on disk
# outside SELECTED_THIS_RUN is an older run's, not this one's.
LOCAL_RUN = False
# Testing directory -> the slow storage figures of any pass of this
# invocation. Under --repeat only the last pass's run_result.json survives,
# so a slow first pass would otherwise vanish from the summary while its
# record stays in the history (CodeRabbit on #219).
SLOW_STORAGE_SEEN = {}
# Testing directories where any non-skipped pass of this invocation took no
# storage measurement: under --repeat a later complete probe would otherwise
# hide that pass's (CodeRabbit on #219).
UNPROBED_SEEN = set()
# What a pass leaves in Testing/ that the summary reads.
GATE_FILES = (
    RUN_RESULT_FILENAME,
    IMAGE_RESULTS_FILENAME,
    NUMERIC_RESULTS_FILENAME,
    CSV_RESULTS_FILENAME,
    TEXT_RESULTS_FILENAME,
    BASELINE_SOURCE_FILENAME,
)


UNWRITTEN_KEY = "\0unwritten run result"
JUDGED_KEY = "\0judged run result"


def snapshot_gate_files(testing_dir):
    """{file name: bytes, or None when absent} of one vignette's gate files,
    and the result this invocation holds for it in memory, if any (pre-review
    of #267)."""
    real = os.path.realpath(testing_dir)
    out = {UNWRITTEN_KEY: UNWRITTEN_RESULTS.get(real), JUDGED_KEY: JUDGED.get(real)}
    for name in GATE_FILES:
        try:
            with open(os.path.join(testing_dir, name), "rb") as handle:
                out[name] = handle.read()
        except OSError:
            out[name] = None
    return out


def _result_time(testing_dir):
    """When run_result.json was written (newer_than_result goes by it)."""
    with contextlib.suppress(OSError):
        return os.stat(os.path.join(testing_dir, RUN_RESULT_FILENAME)).st_mtime_ns
    return None


def _set_result_time(testing_dir, ended):
    """Give a result that is put back the time of the one it stands for."""
    # Only the owner may set it (a clone shared by a group).
    with contextlib.suppress(OSError):
        if ended is not None:
            os.utime(os.path.join(testing_dir, RUN_RESULT_FILENAME), ns=(ended, ended))


def restore_gate_files(testing_dir, snapshot):
    """Put an earlier pass's gate files back. output/ stays the last pass's:
    when that pass cannot vouch for it, the restored result says so, and it
    keeps the last result's time, or --generate-metrics --bless would take the
    output as the restored pass's (pre-review of #267)."""
    refused = not_blessable(read_run_result(testing_dir))
    ended = _result_time(testing_dir)
    now = _saved_result(testing_dir)
    real = os.path.realpath(testing_dir)
    job_note = isinstance(now, dict) and now.get("submitted_job")
    job_note = job_note or real in REFUSED_HERE  # one that cannot be read too
    if refused and not job_note:  # a note stays, and is refused as it is
        snapshot = _with_refusal(snapshot, refused)
    snapshot = dict(snapshot)
    held = snapshot.pop(UNWRITTEN_KEY, None)
    judged = snapshot.pop(JUDGED_KEY, None)
    if job_note:
        # A job was submitted meanwhile and is collected by this note: what the
        # pass found is reported from memory.
        content = snapshot.pop(RUN_RESULT_FILENAME, None)
        if judged is None:
            judged = held
        if judged is None and content is not None:
            with contextlib.suppress(ValueError):
                judged = json.loads(content)
    elif held is None:
        UNWRITTEN_RESULTS.pop(real, None)
    else:
        UNWRITTEN_RESULTS[real] = held
    JUDGED.pop(real, None)
    if isinstance(judged, dict):
        JUDGED[real] = judged
    for name, content in snapshot.items():
        path = os.path.join(testing_dir, name)
        if content is None:
            try:
                os.remove(path)
            except OSError:
                pass
        else:
            with open(path, "wb") as handle:
                handle.write(content)
    if snapshot.get(RUN_RESULT_FILENAME) is not None:
        _set_result_time(testing_dir, ended)


def _with_refusal(snapshot, refused):
    """snapshot, its result marked with why the output must not be blessed."""
    marked = dict(snapshot)
    if marked.get(UNWRITTEN_KEY) is not None:
        marked[UNWRITTEN_KEY] = dict(marked[UNWRITTEN_KEY], output_refused=refused)
    # A result that cannot be read is refused as it is.
    with contextlib.suppress(TypeError, ValueError):
        result = dict(json.loads(marked.get(RUN_RESULT_FILENAME)))
        result["output_refused"] = refused
        marked[RUN_RESULT_FILENAME] = json.dumps(result, indent=4).encode()
    return marked


TOOL_EXECUTABLES = ("pvbatch", "pvpython", "visit")


def host_hardware():
    """CPU model, logical CPU count and memory size of this host, once."""
    global _HOST_HARDWARE
    if _HOST_HARDWARE is None:
        info = {"logical_cpus": os.cpu_count()}
        try:
            with open("/proc/cpuinfo", "r") as handle:
                for line in handle:
                    if line.startswith("model name"):
                        info["cpu_model"] = line.split(":", 1)[1].strip()
                        break
        except OSError:
            pass
        if "cpu_model" not in info and sys.platform.startswith("linux"):
            # ARM's /proc/cpuinfo has no "model name", only implementer and
            # part numbers; lscpu names the core (a GH200 node: Neoverse-V2).
            model = lscpu_model_name()
            if model:
                info["cpu_model"] = model
        try:
            with open("/proc/meminfo", "r") as handle:
                for line in handle:
                    if line.startswith("MemTotal:"):
                        info["memory_total_gb"] = round(
                            int(line.split()[1]) / 2.0**20, 1
                        )
                        break
        except (OSError, ValueError, IndexError):
            pass
        if sys.platform == "win32":
            info.update(windows_hardware())
        info.update(host_environment())
        _HOST_HARDWARE = info
    return dict(_HOST_HARDWARE)


def lscpu_model_name():
    """The "Model name" lscpu reports, or None. Newer lscpu indents it under
    "Vendor ID"; "-" means it does not know. A host with two core types
    (big.LITTLE) lists one per type: all are kept, joined with " / "."""
    try:
        result = subprocess.run(
            ["lscpu"],
            capture_output=True,
            text=True,
            timeout=10,
            env=dict(os.environ, LC_ALL="C"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    names = []
    for line in (result.stdout or "").splitlines():
        key, _, value = line.strip().partition(":")
        value = " ".join(value.split())
        if key == "Model name" and value and value != "-" and value not in names:
            names.append(value)
    return " / ".join(names) or None


def _windows_registry(path, names):
    """{name: value} from HKEY_LOCAL_MACHINE\\path; missing names left out."""
    out = {}
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            for name in names:
                try:
                    out[name] = winreg.QueryValueEx(key, name)[0]
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    return out


def windows_hardware():
    """CPU model and memory on Windows, where /proc does not exist (render-01)."""
    info = {}
    cpu = _windows_registry(
        r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", ["ProcessorNameString"]
    )
    if cpu.get("ProcessorNameString"):
        info["cpu_model"] = " ".join(cpu["ProcessorNameString"].split())
    try:
        import psutil

        info["memory_total_gb"] = round(psutil.virtual_memory().total / 2.0**30, 1)
    except Exception:  # noqa: BLE001 - psutil is in the documented venv
        pass
    return info


def windows_release():
    """'Windows 11 Pro (build 26300.7171)' from the registry, or None.

    ProductName still says "Windows 10" on Windows 11, so the major version
    comes from the build number: 22000 and later is Windows 11.
    """
    reg = _windows_registry(
        r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
        ["ProductName", "EditionID", "CurrentBuild", "UBR"],
    )
    build = str(reg.get("CurrentBuild", ""))
    if not build.isdigit():
        return None
    name = reg.get("ProductName", "Windows")
    if int(build) >= 22000:
        name = name.replace("Windows 10", "Windows 11")
    ubr = reg.get("UBR")
    return "{0} (build {1}{2})".format(
        name, build, ".{0}".format(ubr) if ubr is not None else ""
    )


def host_environment():
    """What a system update changes, so a step in the history can be tied to one.

    OS release, the CPU frequency governor, and each GPU with its driver.
    Read once per invocation; a field that cannot be read is left out
    rather than guessed. No host names or paths.
    """
    env = {}
    try:
        with open("/etc/os-release", "r") as handle:
            for line in handle:
                if line.startswith("PRETTY_NAME="):
                    env["os_release"] = line.split("=", 1)[1].strip().strip('"')
                    break
    except OSError:
        pass
    if sys.platform == "win32":
        release = windows_release()
        if release:
            env["os_release"] = release
    try:
        with open(
            "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor", "r"
        ) as handle:
            env["cpu_governor"] = handle.read().strip()
    except OSError:
        pass
    env.update(host_platform())
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run(
                [
                    smi,
                    "--query-gpu=name,driver_version",
                    "--format=csv,noheader",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            gpus = [
                {"name": name.strip(), "driver": driver.strip()}
                for name, _, driver in (
                    line.rpartition(",") for line in out.stdout.splitlines()
                )
                if name.strip()
            ]
            if out.returncode == 0 and gpus:
                env["gpus"] = gpus
        except (OSError, subprocess.SubprocessError):
            pass
    return env


def _git(*args):
    """Output of a git command in this repository, or None."""
    try:
        result = subprocess.run(
            ["git", "-C", REPO_ROOT] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            universal_newlines=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def repo_state():
    """{"commit": short sha, "dirty": bool} for the checkout, as it is now.

    Taken just before each vignette launches, so a checkout edited during
    a suite run is recorded as it was for each vignette. Dirty counts
    tracked files only, and not the history files, which every recorded run
    changes.
    """
    state = {"commit": _git("rev-parse", "--short=12", "HEAD")}
    status = _git("status", "--porcelain", "--untracked-files=no")
    if status is not None:
        state["dirty"] = any(
            "performance_metrics_" not in line for line in status.splitlines()
        )
    return state


def resolve_wrapper(path, depth=3):
    """The program a small wrapper script hands over to, else `path` itself.

    The Shaheen suites reach pvbatch through a wrapper written into a fresh
    per-job directory (shaheen_pv_suite.sbat), so hashing the wrapper's path
    would give every job a new build id. A script under 4 KB whose last
    `exec` names an existing executable is followed, up to `depth` levels.
    Anything else (a binary, VisIt's own launcher script, an exec through a
    variable) is the build itself.
    """
    resolved = os.path.realpath(path)
    for _ in range(depth):
        try:
            if os.path.getsize(resolved) > 4096:
                break
            with open(resolved, "rb") as handle:
                text = handle.read().decode("utf-8", "replace")
        except OSError:
            break
        if not text.startswith("#!"):
            break
        target = None
        for line in text.splitlines():
            words = line.strip().split()
            if len(words) >= 2 and words[0] == "exec":
                target = words[1].strip("\"'")
        if not target or not os.path.isfile(target) or not os.access(target, os.X_OK):
            break
        resolved = os.path.realpath(target)
    return resolved


def build_identity(run_result, args):
    """The tool, version, renderer and an install fingerprint for a run."""
    command = (run_result or {}).get("command") or []
    executable = next(
        (part for part in command if os.path.basename(str(part)) in TOOL_EXECUTABLES),
        None,
    )
    # The suite being run names the tool; a version flag is optional.
    test_type = str(getattr(args, "test_type", "")).lower()
    if is_insitu(test_type):
        tool = "insitu"
    else:
        tool = "visit" if test_type == "visit" else "paraview"
    if tool == "insitu":
        # Each variant's backend and its version are in the record's insitu
        # list; the run as a whole has no one tool version. Its launcher is
        # the one run_local.sh gave the simulation, not the bash running it.
        version = None
        launcher = (run_result or {}).get("launcher")
    else:
        version = args.visit_version if tool == "visit" else args.paraview_version
        launcher = os.path.basename(str(command[0])) if command else None
    build = {
        "tool": tool,
        "version": version,
        "launcher": launcher,
        "ranks": getattr(args, "ranks", None),
    }
    if tool == "insitu":
        # One history holds several rank counts; runs are compared with those
        # on the same ranks, nodes and threads (drift.setup).
        build["nodes"] = getattr(args, "nodes", None)
        # What run_tests.py used, or would have: a result need not say.
        build["threads"] = (run_result or {}).get("threads") or insitu_threads(
            getattr(args, "threads", None)
        )
    if executable:
        resolved = resolve_wrapper(str(executable))
        build["id"] = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:12]
    if (run_result or {}).get("opengl_window"):
        build["opengl_window"] = run_result["opengl_window"]
    if (run_result or {}).get("launcher_spec"):
        # The in situ suite's whole GS_LAUNCHER (the site's binding and
        # srun options); "launcher" is its name, as for the other suites.
        build["launcher_spec"] = run_result["launcher_spec"]
    return build


def baseline_identity(test_dir, comparison_results):
    """Which baselines a run was judged against.

    `ref` is --baseline-ref (null: the working tree), `commit` the last
    commit that touched this vignette's Testing/Baseline/ at that ref, and
    `image_sources` how many images came from the shared set and how many
    from this machine's own directory.
    """
    relative = os.path.join(
        os.path.relpath(os.path.realpath(test_dir), REPO_ROOT), "Testing", "Baseline"
    )
    commit = _git(
        "log", "-1", "--format=%h", BASELINE_REF_COMMIT or "HEAD", "--", relative
    )
    sources = {}
    for result in comparison_results or []:
        source = result.get("baseline") or (
            None if result.get("status") == verify.STATUS_UNBASELINED else "shared"
        )
        if source:
            sources[source] = sources.get(source, 0) + 1
    return {"ref": BASELINE_REF_NAME, "commit": commit, "image_sources": sources}


def comparison_verdicts(
    run_result, comparison_results, numeric, csv_results, text_match, gpu_exempt=False
):
    """The verdict each gate reached on this run, as recorded with it.

    Each gate's entry is raw, what the comparison found. `passed` is the
    verdict of the comparison gates (run, image, numeric, CSV, text) as the
    summary report judges them: a vignette that needs a GPU
    (is_gpu_test_allowed_to_fail) on a --non_gpu_machine is exempt from
    every gate, and `gpu_exempt` says so. The performance gate is not part
    of it: it compares this record with the history after the record is
    written, and its verdict lives in the summary report (and drift on the
    dashboard). Without that, ex00 on every CPU node
    would read as a failure: its legacy text baseline names the GPU's OpenGL
    vendor.
    """
    images = {}
    for result in comparison_results or []:
        status = result.get("status", "UNKNOWN")
        images[status] = images.get(status, 0) + 1
    image_failed = any(verify.is_image_failure(status) for status in images)
    verdicts = {
        "run": bool((run_result or {}).get("succeeded", False)),
        "image": None if not images else ("FAIL" if image_failed else "PASS"),
        "image_statuses": images,
        "numeric": (numeric or {}).get("status"),
        "csv": None,
        "text": text_match,
    }
    if csv_results:
        bad = any(
            item.get("status") not in ("PASS", None)
            or item.get("mismatches")
            or item.get("row_count_delta")
            for item in csv_results
        )
        verdicts["csv"] = "FAIL" if bad else "PASS"
    gates = [
        verdicts["image"] != "FAIL",
        verdicts["numeric"] in (None, "PASS"),
        verdicts["csv"] != "FAIL",
        text_match is not False,
    ]
    verdicts["passed"] = bool(gpu_exempt) or (verdicts["run"] and all(gates))
    if gpu_exempt:
        verdicts["gpu_exempt"] = True
    return verdicts


# ---------------------------------------------------------------------------
# Baseline management
# ---------------------------------------------------------------------------
# Set by use_baseline_ref(): a directory holding every Testing/Baseline/ tree
# of the repository as it was at a git ref, at its repository-relative path.
BASELINE_REF_ROOT = None
BASELINE_REF_NAME = None
# The full commit that ref resolved to, for git commands; NAME is a label.
BASELINE_REF_COMMIT = None
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def use_baseline_ref(ref):
    """Read every baseline from git ref `ref` instead of the working tree.

    WHY: re-blessing for a new build overwrites the old images, so the
    previous build can no longer be retested on a machine (after a system
    change, or to confirm a rollback) against the images it was blessed
    with. Git still has them. Tag the commit whose baselines match a build
    (baselines/visit-3.4.2-paraview-6.1.0) and pass it here: the suite
    extracts each */Testing/Baseline/ tree at that ref into a temporary
    directory and judges against it, with the usual machine-then-shared
    lookup. The working tree is not touched. Only the baselines move: a
    vignette that changed since `ref` runs as it is now.
    """
    global BASELINE_REF_ROOT, BASELINE_REF_NAME, BASELINE_REF_COMMIT
    try:
        commit = subprocess.check_output(
            ["git", "-C", REPO_ROOT, "rev-parse", "--verify", ref + "^{commit}"],
            stderr=subprocess.STDOUT,
            universal_newlines=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(
            "--baseline-ref {0}: not a commit or tag in this repository "
            "(fetch tags with `git fetch --tags`): {1}".format(
                ref, getattr(exc, "output", exc)
            )
        )
    root = tempfile.mkdtemp(prefix="vv-baselines-")
    atexit.register(shutil.rmtree, root, True)
    archive = subprocess.run(
        [
            "git",
            "-C",
            REPO_ROOT,
            "archive",
            "--format=tar",
            commit,
            "--",
            ":(glob)**/Testing/Baseline/**",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if archive.returncode != 0:
        raise SystemExit(
            "--baseline-ref {0}: git archive failed: {1}".format(
                ref, archive.stderr.decode(errors="replace").strip()
            )
        )
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        members = [m for m in tar.getmembers() if m.isfile() or m.isdir()]
        tar.extractall(root, members=members)
    BASELINE_REF_ROOT = root
    BASELINE_REF_NAME = "{0} ({1})".format(ref, commit[:12])
    BASELINE_REF_COMMIT = commit
    print(
        "Baselines from {0} ({1}), {2} file(s); the working tree's are "
        "ignored.".format(ref, commit[:12], sum(1 for m in members if m.isfile()))
    )


def baseline_root(test_dir):
    """The Testing/Baseline/ directory a test is judged against."""
    if BASELINE_REF_ROOT is None:
        return os.path.join(test_dir, "Testing", "Baseline")
    relative = os.path.relpath(os.path.realpath(test_dir), REPO_ROOT)
    if (
        relative == ".."
        or relative.startswith(".." + os.sep)
        or os.path.isabs(relative)
    ):
        # A test outside this repository has no baselines at the ref, and
        # joining a "../" path would leave the extracted tree.
        raise SystemExit(
            "--baseline-ref: {0} is not inside {1}, whose history the ref "
            "belongs to".format(test_dir, REPO_ROOT)
        )
    return os.path.join(BASELINE_REF_ROOT, relative, "Testing", "Baseline")


def machine_baseline_dir(test_dir, machine_name):
    """Where this machine's own image baselines live: Testing/Baseline/<machine_name>/.

    Images are the one gate that legitimately differs between machines: every
    renderer draws its own Surface LIC noise, Mesa and a GPU shade a surface a
    few levels apart, and ex06 on Shaheen differed from the workstation
    baseline over 64% of the frame while being the right picture (21 Oct
    2026). Numeric, CSV and text baselines stay shared because they do not
    depend on the renderer. The machine directory is used automatically once
    it exists; --machine-baselines creates it (with --bless) and selects it.
    """
    return os.path.join(baseline_root(test_dir), machine_name)


def resolve_machine_name(args):
    """The configuration name every per-machine file is keyed by."""
    return args.machine_name if args.machine_name else platform.uname().node


def resolve_baseline_machine(args):
    """Whose per-machine image baselines this run is judged against.

    The run's own configuration unless --baseline-machine names another that
    renders the same pixels: VisIt on an Ibex GPU node draws ex06 bit for bit
    as on an Ibex CPU node (15 Nov 2026), and a second copy of the same
    images would break the one-baseline-per-site-per-renderer rule.
    """
    return getattr(args, "baseline_machine", None) or resolve_machine_name(args)


def create_baseline_images(output_dir, max_images=5, baseline_dir=None):
    """Copy rendered images into the baseline directory.

    Called only under --bless. During a normal run a missing baseline is a
    failure, because a baseline created from the run it is about to be
    compared against is not a test. `baseline_dir` defaults to the shared
    Testing/Baseline; --machine-baselines passes the machine's own directory.
    """
    output_images_dir = os.path.join(output_dir, "output")
    if baseline_dir is None:
        baseline_dir = os.path.join(output_dir, "Testing", "Baseline")
    os.makedirs(baseline_dir, exist_ok=True)

    if not os.path.exists(output_images_dir):
        print(
            "No output images found in {0}. Skipping baseline creation.".format(
                output_images_dir
            )
        )
        return []

    selected_images = verify.list_output_images(
        output_images_dir, max_images=max_images
    )
    for image in selected_images:
        shutil.copy(
            os.path.join(output_images_dir, image), os.path.join(baseline_dir, image)
        )
        print("  blessed image: {0}".format(image))
    return selected_images


def bless_numeric_baseline(test_dir):
    """Copy the structured results JSON into the baseline directory."""
    script_name = vignette_script_name(test_dir)
    results_name = "{0}_results.json".format(script_name)
    produced = os.path.join(test_dir, "Testing", results_name)
    if not os.path.exists(produced):
        return None

    baseline_dir = os.path.join(test_dir, "Testing", "Baseline")
    os.makedirs(baseline_dir, exist_ok=True)
    destination = os.path.join(baseline_dir, results_name)
    shutil.copy(produced, destination)
    print("  blessed metrics: {0}".format(results_name))
    return destination


def bless_csv_baselines(test_dir):
    """Copy every declared numeric CSV extract into the baseline directory."""
    declared = declared_numeric_extracts(test_dir)
    if not declared:
        return []

    output_dir = os.path.join(test_dir, "output")
    baseline_dir = os.path.join(test_dir, "Testing", "Baseline")
    os.makedirs(baseline_dir, exist_ok=True)

    blessed = []
    for item in declared:
        filename = item["file"]
        produced = os.path.join(output_dir, filename)
        if not os.path.exists(produced):
            print(
                "  cannot bless {0}: the vignette declared it but did not "
                "write it".format(filename)
            )
            continue
        shutil.copy(produced, os.path.join(baseline_dir, filename))
        print("  blessed numeric extract: {0}".format(filename))
        blessed.append(filename)
    return blessed


def bless_test(test_dir, args):
    """Record baselines for one vignette from the run that just happened.

    Images go to Testing/Baseline/<machine_name>/ under --machine-baselines,
    otherwise to the shared Testing/Baseline/. Numeric and CSV baselines are
    always shared: they describe the data, not the renderer. Returns whether
    anything was recorded.
    """
    print("Blessing baselines for {0}".format(os.path.basename(test_dir)))
    if getattr(args, "machine_baselines", False):
        # Images only. The shared numeric and CSV baselines describe the data
        # and belong to whoever blessed them on the reference machine; the
        # first per-machine bless on Shaheen silently replaced ex06's shared
        # results JSON with Shaheen's numbers (21 Oct 2026).
        image_dir = machine_baseline_dir(test_dir, resolve_baseline_machine(args))
        print("  image baselines for this machine only: {0}".format(image_dir))
        print("  numeric and CSV baselines left as they are (shared)")
        return bool(
            create_baseline_images(
                test_dir, max_images=args.max_baseline_images, baseline_dir=image_dir
            )
        )
    # The shared set is the reference machine's own. Refuse to overwrite it from
    # anywhere else unless told to: every shared image baseline was blessed on
    # KW61316.kaust.edu.sa (ParaView 6.1.0, GPU), the CI's Mesa runner passes
    # against it, and a bless from Shaheen would quietly replace it with Mesa
    # frames. Other machines bless with --machine-baselines.
    reference = shared_baseline_host(test_dir)
    here = platform.uname().node
    if reference and reference != here and not getattr(args, "bless_shared", False):
        print(
            "  REFUSED: the shared baselines were blessed on {0}; this is {1}. "
            "Use --bless --machine-baselines to record this machine's own images, "
            "or --bless-shared to replace the reference set on purpose.".format(
                reference, here
            )
        )
        return False
    images = create_baseline_images(test_dir, max_images=args.max_baseline_images)
    numbers = bless_numeric_baseline(test_dir)
    extracts = bless_csv_baselines(test_dir)
    return bool(images or numbers or extracts)


def shared_baseline_host(test_dir):
    """Host that blessed the shared baselines, read from the results JSON there."""
    script_name = vignette_script_name(test_dir)
    path = os.path.join(baseline_root(test_dir), "{0}_results.json".format(script_name))
    try:
        with open(path, "r") as handle:
            document = json.load(handle)
        return document.get("hostname") or document.get("host")
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------
def resize_to_match(baseline_image, output_image):
    """Deprecated shim retained so external callers do not break.

    The suite no longer resizes before diffing: a resolution change is a
    regression to report, most often an offscreen job that silently fell back
    to software rendering. Kept as an identity function with a warning.
    """
    print(
        "Warning: resize_to_match() is deprecated and no longer used. "
        "Resolution mismatches are reported as failures instead."
    )
    return output_image


def compare_images(baseline_dir, output_dir, selected_images=None, tolerance=None):
    """Compare rendered images against baselines at native resolution.

    `selected_images` is accepted for backwards compatibility; when supplied
    it restricts the comparison to those filenames. When omitted, every
    baselined image is compared, which is the stronger check because it
    catches a vignette that has stopped producing an image entirely.
    """
    if tolerance is None:
        tolerance = verify.DEFAULT_IMAGE_TOLERANCE

    output_images_dir = os.path.join(output_dir, "output")

    if selected_images:
        results = []
        for image in selected_images:
            results.append(
                verify.compare_single_image(
                    os.path.join(baseline_dir, image),
                    os.path.join(output_images_dir, image),
                    tolerance=tolerance,
                )
            )
        return results

    return verify.compare_image_sets(
        baseline_dir, output_images_dir, tolerance=tolerance
    )


def compare_images_per_machine(
    shared_dir, machine_dir, machine_name, output_dir, tolerance
):
    """Compare each baselined image, preferring this machine's own baseline.

    The driving list is the union of the shared and machine baselines, so a
    vignette that stops producing an image is still MISSING OUTPUT. An image
    the machine directory lacks falls back to the shared one, so only the
    images that genuinely differ per renderer need blessing per machine. Each
    result records which baseline it was judged against.
    """
    output_images_dir = os.path.join(output_dir, "output")
    shared = set(verify.list_baseline_images(shared_dir))
    own = set(verify.list_baseline_images(machine_dir))
    results = []
    for name in sorted(shared | own):
        source_dir, source = (
            (machine_dir, machine_name) if name in own else (shared_dir, "shared")
        )
        result = verify.compare_single_image(
            os.path.join(source_dir, name),
            os.path.join(output_images_dir, name),
            tolerance=tolerance,
        )
        result["baseline"] = source
        results.append(result)
    for name in verify.list_output_images(output_images_dir):
        if name not in shared and name not in own:
            results.append(
                {
                    "image": name,
                    "status": verify.STATUS_UNBASELINED,
                    "detail": "Produced by the run but not covered by a baseline. "
                    "Re-run with --bless (and a large enough --max-baseline-images) to record it.",
                    "tolerance_fraction": tolerance,
                }
            )
    return results


def compare_text_files(output_log, known_good_value_path, ignore_patterns=None):
    """Legacy text comparison, preserved verbatim. See verify.compare_text_files."""
    return verify.compare_text_files(output_log, known_good_value_path, ignore_patterns)


def declared_numeric_extracts(test_dir):
    """The CSV extracts a vignette declared in its last results JSON.

    Read from the produced results rather than inferred from the output
    directory, because write_timing_csv() also writes a CSV there and a
    wall-clock file compared against a baseline is a test that fails whenever
    the machine is busy. Only what the vignette explicitly declared is
    compared.
    """
    script_name = vignette_script_name(test_dir)
    results_path = os.path.join(
        test_dir, "Testing", "{0}_results.json".format(script_name)
    )
    if not os.path.exists(results_path):
        return []

    try:
        with open(results_path, "r") as handle:
            document = json.load(handle)
    except (ValueError, OSError):
        return []

    # A run killed before it wrote its results can leave a file of another
    # shape (render-01, 30 Nov 2026: a list crashed the whole suite here).
    if not isinstance(document, dict):
        return []
    declared = document.get("numeric_extracts") or []
    return [item for item in declared if isinstance(item, dict) and item.get("file")]


def declared_image_tolerance(test_dir):
    """The image tolerance a vignette asked for, or None.

    Read from the results JSON the run just produced, the same way declared
    CSV extracts are. A vignette knows how noisy its own rendering is; the
    suite default should not have to be loosened for every vignette because
    one of them needs slack.
    """
    script_name = vignette_script_name(test_dir)
    results_path = os.path.join(
        test_dir, "Testing", "{0}_results.json".format(script_name)
    )
    if not os.path.exists(results_path):
        return None
    try:
        with open(results_path, "r") as handle:
            document = json.load(handle)
    except (ValueError, OSError):
        return None

    if not isinstance(document, dict):
        return None
    value = document.get("image_tolerance")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compare_csv_extracts(test_dir, args):
    """Compare every declared CSV extract against its blessed baseline.

    Returns a list of verify.compare_csv results, or an empty list for a
    vignette that declares none -- which is every vignette except ex12 in
    each suite, and which is not a failure.
    """
    declared = declared_numeric_extracts(test_dir)
    if not declared:
        return []

    output_dir = os.path.join(test_dir, "output")
    baseline_dir = baseline_root(test_dir)

    results = []
    for item in declared:
        filename = item["file"]
        result = verify.compare_csv(
            os.path.join(baseline_dir, filename),
            os.path.join(output_dir, filename),
            key_columns=item.get("key_columns"),
            ignore_columns=item.get("ignore_columns"),
            rtol=float(item.get("rtol", args.rtol)),
            atol=float(item.get("atol", args.atol)),
        )
        result["file"] = filename
        results.append(result)
        print(
            "\tCSV {0}: {1}{2}".format(
                filename,
                result.get("status"),
                " ({0} mismatch(es))".format(len(result.get("mismatches", [])))
                if result.get("mismatches")
                else "",
            )
        )
    return results


def compare_numeric_results(test_dir, args):
    """Compare the structured results JSON against its baseline."""
    script_name = vignette_script_name(test_dir)
    results_name = "{0}_results.json".format(script_name)

    produced = os.path.join(test_dir, "Testing", results_name)
    baseline = os.path.join(baseline_root(test_dir), results_name)

    if not os.path.exists(produced) and not os.path.exists(baseline):
        # This vignette does not emit structured results. Nothing to compare,
        # and nothing to complain about -- older vignettes are unaffected.
        return None

    return verify.compare_results_json(
        baseline, produced, rtol=args.rtol, atol=args.atol
    )


def is_gpu_test_allowed_to_fail(test_dir):
    """Tests that legitimately fail without a GPU."""
    gpu_required_tests = [
        "ex00_pvQuery",
        "ex08_pvBackendCheck",
        "ex08_visitBackendCheck",
    ]

    parent_dir = os.path.basename(os.path.dirname(test_dir))
    if VIGNETTE_DIR_RE.match(parent_dir):
        return parent_dir in gpu_required_tests
    return False


# ---------------------------------------------------------------------------
# Failure gate
# ---------------------------------------------------------------------------
def did_not_run(testing_dir):
    """True when this run selected the vignette and it left no readable
    run_result.json: it failed to run, whatever older outputs remain."""
    return (
        os.path.realpath(testing_dir) in SELECTED_THIS_RUN
        and read_run_result(testing_dir) is None
    )


def suite_failure(run_result):
    """Why the suite itself failed this run, or None: output that did not
    come back from --stage-dir, or a run stopped before it finished. Never
    excused as a skip or a GPU exemption (CodeRabbit on #267)."""
    if not run_result:
        return None
    if run_result.get("staging_error"):
        return "staging: {0}".format(run_result["staging_error"])
    if run_result.get("interrupted"):
        return "stopped before it finished ({0})".format(run_result["interrupted"])
    if run_result.get("suite_error"):
        return "suite error: {0}".format(run_result["suite_error"])
    return None


def not_blessable(run_result):
    """Why a run's output must not become baselines, or None: only when the
    vignette itself reported, in this run, that it reached its end. A failed
    comparison, or a failed check of the vignette's own, is no reason (new
    baselines are for that); a crash, a timeout or a run that never started
    leaves partial or old output (pre-review of #267)."""
    if not run_result:
        return (
            "no {0}, so nothing says the run that wrote this output finished; "
            "run the vignette with --bless".format(RUN_RESULT_FILENAME)
        )
    if run_result.get("output_refused"):
        return "the output is the last pass's, not this result's, and {0}".format(
            run_result["output_refused"]
        )
    if suite_failure(run_result):
        return suite_failure(run_result)
    if run_result.get("submitted_job"):
        return (
            "it ran as Slurm job {0}, not in this suite; run the vignette with "
            "--bless".format(run_result["submitted_job"])
        )
    if run_result.get("timed_out"):
        return "the run timed out, so its output may be partial"
    if run_result.get("skipped"):
        return "the vignette was skipped, so it wrote no output"
    if run_result.get("vignette_status") not in ("ok", "failed"):
        return (
            "the vignette did not report that it reached its end (status {0}), "
            "so its output may be partial or an earlier run's".format(
                run_result.get("vignette_status", "not recorded")
            )
        )
    return None


def newer_than_result(test_dir):
    """Why output on disk is not the saved result's, or None: a file that
    --bless reads is newer than run_result.json, which a run writes last. A
    job sent with --submit writes output but no result, so an earlier run's
    result would vouch for it, finished or not (CodeRabbit on #267)."""
    testing_dir = os.path.join(test_dir, "Testing")
    paths = [os.path.join(testing_dir, vignette_script_name(test_dir) + RESULTS_SUFFIX)]
    try:
        for root, _, names in os.walk(
            os.path.join(test_dir, "output"), onerror=_unlisted
        ):
            paths.extend(os.path.join(root, name) for name in names)
        written = os.stat(os.path.join(testing_dir, RUN_RESULT_FILENAME)).st_mtime_ns
        for path in paths:
            if os.path.exists(path) and os.stat(path).st_mtime_ns > written:
                return (
                    "{0} is newer than {1}, so another run (a submitted job, say) "
                    "may have written it, and nothing says that run finished; "
                    "run the vignette with --bless".format(
                        os.path.relpath(path, test_dir), RUN_RESULT_FILENAME
                    )
                )
    except OSError as exc:
        return "cannot tell which run wrote the output: {0}".format(exc)
    return None


def _unlisted(exc):
    # os.walk skips a directory it cannot list unless told; a missing output/
    # has nothing to bless.
    if not isinstance(exc, FileNotFoundError):
        raise exc


def gpu_exemption_applies(testing_dir, non_gpu_machine):
    """The GPU exemption excuses a GPU result on a CPU machine, never a
    vignette that did not run. One rule for the exit status (check_failure)
    and for the verdicts written into the history (CodeRabbit on #213)."""
    if not (
        is_gpu_test_allowed_to_fail(testing_dir)
        and non_gpu_machine
        and not did_not_run(testing_dir)
    ):
        return False
    # Nor output that did not come back from --stage-dir, or a run that was
    # stopped: those failed because of the suite, not the GPU (CodeRabbit on
    # #267).
    return suite_failure(read_run_result(testing_dir)) is None


def check_failure(test_dir, non_gpu_machine):
    """Decide whether a vignette failed.

    `test_dir` is the vignette's Testing/ directory. Five independent gates,
    any one of which fails the test:

      1. the subprocess exit code recorded by run_tests.py
      2. image comparison verdicts
      3. numeric comparison of the structured results
      4. numeric comparison of declared CSV extracts
      5. the legacy text comparison

    The original checked only (5).
    """
    reasons = []

    run_result = read_run_result(test_dir)

    # -- 0. a vignette that declared itself skipped ----------------------
    # Its input is absent by design. It produced no images, no results and no
    # extracts, so every gate below would be comparing this run's nothing
    # against the committed baseline's something. Nothing here failed,
    # unless its files did not come back from --stage-dir: then they are
    # missing, skip or not (CodeRabbit on #267).
    if (
        run_result is not None
        and run_result.get("skipped")
        and not suite_failure(run_result)
    ):
        return False

    # -- 0b. selected but no result --------------------------------------
    # This run set out to run the vignette and it left no run_result.json:
    # it did not run, whatever older outputs the comparisons below find
    # (with --generate-metrics they can all pass). The same rule as the
    # summary report, so the exit status and the report agree.
    if did_not_run(test_dir):
        reasons.append("no {0}: the vignette did not run".format(RUN_RESULT_FILENAME))

    # -- 1. subprocess exit code ----------------------------------------
    if run_result is not None and not run_result.get("succeeded", False):
        detail = "exit code {0}".format(run_result.get("returncode"))
        if run_result.get("timed_out"):
            detail += " (timed out)"
        if run_result.get("error"):
            detail += " ({0})".format(run_result["error"])
        if suite_failure(run_result):
            detail += " ({0})".format(suite_failure(run_result))
        reasons.append("vignette process failed: {0}".format(detail))

    # -- 2. image comparison ---------------------------------------------
    image_file = os.path.join(test_dir, IMAGE_RESULTS_FILENAME)
    if os.path.exists(image_file):
        try:
            with open(image_file, "r") as handle:
                image_results = json.load(handle)
        except ValueError:
            reasons.append("{0} is not valid JSON".format(IMAGE_RESULTS_FILENAME))
            image_results = []

        for result in image_results:
            if verify.is_image_failure(result.get("status", "")):
                reasons.append(
                    "image {0}: {1}{2}".format(
                        result.get("image", "<unknown>"),
                        result.get("status"),
                        " -- " + result["detail"] if result.get("detail") else "",
                    )
                )

    # -- 3. numeric comparison -------------------------------------------
    numeric_file = os.path.join(test_dir, NUMERIC_RESULTS_FILENAME)
    if os.path.exists(numeric_file):
        try:
            with open(numeric_file, "r") as handle:
                numeric = json.load(handle)
        except ValueError:
            numeric = {"status": "ERROR", "detail": "invalid JSON"}

        status = numeric.get("status")
        if status in ("FAIL", "ERROR", "MISSING OUTPUT", "NO BASELINE"):
            for item in numeric.get("assertion_failures", []):
                reasons.append(
                    "assertion failed: {0} {1}".format(item["name"], item["detail"])
                )
            for item in numeric.get("mismatches", []):
                reasons.append(
                    "metric {0}: expected {1}, got {2}".format(
                        item["metric"], item["expected"], item["actual"]
                    )
                )
            for key in numeric.get("missing_metrics", []):
                reasons.append("metric no longer reported: {0}".format(key))
            if not reasons or status in ("ERROR", "MISSING OUTPUT", "NO BASELINE"):
                reasons.append(
                    "numeric results {0}: {1}".format(status, numeric.get("detail", ""))
                )

    # -- 4. declared CSV extracts ----------------------------------------
    csv_file = os.path.join(test_dir, CSV_RESULTS_FILENAME)
    if os.path.exists(csv_file):
        try:
            with open(csv_file, "r") as handle:
                csv_results = json.load(handle)
        except ValueError:
            reasons.append("{0} is not valid JSON".format(CSV_RESULTS_FILENAME))
            csv_results = []

        for result in csv_results:
            status = result.get("status")
            name = result.get("file", "<unknown>")
            if status in ("MISSING OUTPUT", "NO BASELINE", "ERROR"):
                reasons.append("csv {0}: {1}".format(name, status))
                continue
            if result.get("row_count_delta"):
                reasons.append(
                    "csv {0}: row count changed by {1}".format(
                        name, result["row_count_delta"]
                    )
                )
            for mismatch in result.get("mismatches", []):
                reasons.append(
                    "csv {0} row {1} column {2}: {3}".format(
                        name,
                        mismatch.get("row"),
                        mismatch.get("column"),
                        mismatch.get(
                            "detail",
                            "expected {0}, got {1}".format(
                                mismatch.get("expected"), mismatch.get("actual")
                            ),
                        ),
                    )
                )

    # -- 5. legacy text comparison ---------------------------------------
    text_comparison_file = os.path.join(test_dir, TEXT_RESULTS_FILENAME)
    if os.path.exists(text_comparison_file):
        try:
            with open(text_comparison_file, "r") as handle:
                text_comparison_results = json.load(handle)
        except ValueError:
            text_comparison_results = []

        for result in text_comparison_results:
            if result.get("logs_match") is False:
                reasons.append("output.log does not match known_good_value.txt")

    if not reasons:
        return False

    if gpu_exemption_applies(test_dir, non_gpu_machine):
        print("\tNon-GPU test failure allowed for {0}:".format(test_dir))
        for reason in reasons:
            print("\t\t- {0}".format(reason))
        return False

    print("\tTest failure in {0}:".format(test_dir))
    for reason in reasons:
        print("\t\t- {0}".format(reason))
    return True


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
def _report_not_run(summary_report, test_status, subdir, reason):
    """Record a vignette this invocation did not run: neither a pass nor a
    failure, but listed, so the report shows the run covered less."""
    print("\t{0}: NOT RUN, {1}".format(subdir, reason))
    test_status["run_succeeded"] = False
    test_status["skipped"] = True
    test_status["skip_reason"] = reason
    summary_report["skipped_tests"].append({subdir: reason})
    summary_report["test_results"][subdir] = test_status


# --merge-summary. The VisIt suite scripts and the workstation recorder run
# ex11 in a second test_suite.py call (it needs a virtual display). That call
# rewrote the summary report from scratch, so the run's report described ex11
# alone: every other vignette read as not run and slow_storage was empty
# although the job log printed SLOW STORAGE (Shaheen jobs 16526447 and
# 16526450, 8 Dec 2026). With --merge-summary a later call keeps an earlier
# call's entries for the vignettes it did not run itself.
def _entry_name(entry):
    """The vignette a summary list entry is about: {name: ...} or name."""
    if isinstance(entry, dict) and len(entry) == 1:
        return next(iter(entry))
    return entry if isinstance(entry, str) else None


def merge_summary(earlier, later, ran):
    """`later`, with `earlier`'s entries for every vignette not in `ran`.

    Every summary list holds entries about one vignette each ({name: ...} or
    the bare name). From `later` only the entries for vignettes it ran, or
    that `earlier` does not know, are taken: its own entries for the rest only
    say "not selected in this run" and would contradict the results kept from
    `earlier`. test_results and the lists follow the same rule.
    """
    known = set(earlier.get("test_results", {}))
    ran = set(ran) | (set(later.get("test_results", {})) - known)
    merged = dict(earlier)
    merged.update(later)
    results = {
        name: status
        for name, status in earlier.get("test_results", {}).items()
        if name not in ran
    }
    results.update(
        {
            name: status
            for name, status in later.get("test_results", {}).items()
            if name in ran
        }
    )
    merged["test_results"] = dict(sorted(results.items()))
    for key in set(earlier) | set(later):
        if key == "baseline_refs":
            continue
        old = earlier.get(key)
        new = later.get(key)
        if not isinstance(old, list) and not isinstance(new, list):
            continue
        kept = [e for e in (old or []) if _entry_name(e) not in ran]
        taken = [e for e in (new or []) if _entry_name(e) in ran and e not in kept]
        merged[key] = sorted(kept + taken, key=lambda e: str(_entry_name(e)))
    # As create_summary_report fills it: each result's baseline_ref once,
    # None (the working tree's baselines) included.
    refs = []
    for status in merged["test_results"].values():
        if isinstance(status, dict) and "baseline_ref" in status:
            if status["baseline_ref"] not in refs:
                refs.append(status["baseline_ref"])
    merged["baseline_refs"] = refs
    # From the merged lists alone: the later call's own flag may come from an
    # entry dropped above (CodeRabbit on #268).
    merged["any_tests_failed"] = any(
        merged.get(key)
        for key in (
            "failed_image_comparisons",
            "failed_text_comparisons",
            "failed_numeric_comparisons",
            "failed_csv_comparisons",
            "failed_runs",
            "significant_performance_changes",
        )
    )
    return merged


# The run a report belongs to. Each suite script sets VV_SUMMARY_RUN once,
# before its first test_suite.py call, and every call stores it in the report
# it writes. --merge-summary merges only into a report carrying the same
# token: a report's age cannot tell this job's first call from an earlier
# job's, or from another job writing the same report on a shared checkout.
SUMMARY_RUN_ENV = "VV_SUMMARY_RUN"


def summary_run_token():
    return os.environ.get(SUMMARY_RUN_ENV) or None


def shared_report_path(test_type, machine_name):
    if is_insitu(test_type):
        test_type = "insitu"  # one report, however the call spells it
    name = "{0}_{1}_summary_report.json".format(
        test_type, machine_name or platform.uname().node
    )
    return os.path.join(os.path.dirname(__file__), name)


def run_report_path(path, token):
    """The run's own copy of its report at `path`: no other run writes it, so
    it is the one a later call merges into. A token that does not fit a file
    name is shortened and told apart by a hash."""
    safe = re.sub(r"[^\w.-]", "_", token, flags=re.ASCII)
    if safe != token or len(safe) > 80:
        digest = hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()
        safe = "{0}-{1}".format(safe[:60], digest[:12])
    return "{0}.{1}.json".format(path[: -len(".json")], safe)


def report_to_merge_into(path, token):
    """(the report this run's earlier call wrote, None), or (None, why there is
    none to merge into). The report at `path` is not read: it may be another
    run's by now (CodeRabbit on #268)."""
    if token is None:
        return None, "${0} is not set".format(SUMMARY_RUN_ENV)
    own = run_report_path(path, token)
    try:
        with open(own) as handle:
            earlier = json.load(handle)
    except FileNotFoundError:
        return None, "there is no earlier report of the run {0!r}".format(token)
    except (OSError, ValueError) as err:
        return None, "{0} is unreadable ({1})".format(own, type(err).__name__)
    if not isinstance(earlier, dict) or not isinstance(
        earlier.get("test_results"), dict
    ):
        return None, "{0} is not a summary report".format(own)
    if earlier.get("summary_run") != token:
        return None, "{0} belongs to the run {1!r}".format(
            own, earlier.get("summary_run")
        )
    return earlier, None


def start_run_report(path, token, merge):
    """Before the first vignette: print the token, which a later
    --merge-summary call has to export, so that it is in the log however this
    call ends. A call that starts the report over also removes the run's own
    file, or a later call would merge into the attempt before, should this one
    stop before it writes its report (CodeRabbit on #268)."""
    if token is None:
        return
    # Flushed: a killed job loses what Python still holds back for a log file.
    print("  summary_run: {0}".format(token), flush=True)
    if not merge:
        with contextlib.suppress(FileNotFoundError):
            os.remove(run_report_path(path, token))


def replace_file(source, target, attempts=5, wait=0.2):
    """os.replace, tried again while Windows refuses it because another
    process (an editor, a virus scanner) has `target` open."""
    for attempt in range(1, attempts + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts:
                raise
            time.sleep(wait)


def write_json_atomic(path, payload):
    """Write `payload` to `path` so a reader never sees half a file."""
    tmp = "{0}.{1}.tmp".format(path, os.getpid())
    try:
        with open(tmp, "w") as handle:
            json.dump(payload, handle, indent=4)
        replace_file(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def create_summary_report(
    test_directory,
    test_type,
    args_machine_name,
    args_non_gpu_machine,
    check_performance=True,
    merge=False,
):
    """Aggregate every vignette's verdict into one report.

    `check_performance` is False under --no-metrics. The performance gate
    compares the two most recent records in the history file, and under
    --no-metrics this run wrote none -- so the gate would compare two earlier
    runs and attribute their difference to this one. Reporting nothing is
    correct; reporting a stale verdict is not.
    """
    summary_report = {
        # The git refs the baselines were read from (--baseline-ref), each
        # vignette's from the run that compared it; null is the working tree.
        "baseline_refs": [],
        "test_results": {},
        "any_tests_failed": False,
        "failed_image_comparisons": [],
        "failed_text_comparisons": [],
        "failed_numeric_comparisons": [],
        "failed_csv_comparisons": [],
        "failed_runs": [],
        "significant_performance_changes": [],
        # Differences between two tool versions, which are information rather
        # than failures. Kept separate from the list above so a deliberate
        # version comparison never reads as a regression.
        "version_comparisons": [],
        # Runs whose time, CPU, memory, I/O or energy moved well outside
        # that vignette's own history on this configuration and build
        # (drift.py). Warnings: they never set any_tests_failed.
        "drift_warnings": [],
        # Vignettes that declared their input absent by design. Not failures,
        # but not passes either: a reader has to be able to see that the run
        # covered less than the whole suite.
        "skipped_tests": [],
        # Vignettes whose storage probe was slow before they started
        # (storage_probe.py): their times may say more about the file system
        # than about the vignette, so the run is worth repeating.
        "slow_storage": [],
        # Vignettes whose probe took no measurement (no data, an error), so
        # "no slow storage" is not claimed for them.
        "storage_probe_unavailable": [],
    }

    machine_name = args_machine_name if args_machine_name else platform.uname().node
    print("\nCreating test summary report for: {0}".format(machine_name))

    subdirectories = discover_vignettes(test_directory, test_type)

    for subdir in subdirectories:
        subdir_path = os.path.join(test_directory, subdir)
        testing_dir = os.path.join(subdir_path, "Testing")

        if not os.path.exists(testing_dir):
            continue

        test_status = {
            "test_name": subdir,
            "run_succeeded": True,
            "image_comparison_passed": True,
            "text_comparison_passed": True,
            "numeric_comparison_passed": True,
            "csv_comparison_passed": True,
            "performance_stable": True,
            "baseline_ref": None,
        }
        failed_pass = FAILED_PASSES.get(os.path.realpath(testing_dir))
        if failed_pass:
            # The gate files below are that failing pass's, restored by main().
            test_status["failed_in_pass"] = "{0} of {1}".format(*failed_pass)
        source_file = os.path.join(testing_dir, BASELINE_SOURCE_FILENAME)
        try:
            with open(source_file, "r") as handle:
                test_status["baseline_ref"] = json.load(handle).get("baseline_ref")
        except (OSError, ValueError, AttributeError):
            pass
        if test_status["baseline_ref"] not in summary_report["baseline_refs"]:
            summary_report["baseline_refs"].append(test_status["baseline_ref"])

        run_result = read_run_result(testing_dir)
        # The same rule as check_failure: a failure of the suite itself is
        # never excused (CodeRabbit on #267).
        gpu_exempt = (
            is_gpu_test_allowed_to_fail(testing_dir)
            and args_non_gpu_machine
            and suite_failure(run_result) is None
        )

        # -- a vignette this invocation did not select --------------------
        # A --test_number run leaves the others' run_result.json from an
        # earlier run on disk, and reporting it would pass off that run's
        # verdict as this one's. Only when this invocation ran vignettes
        # locally (LOCAL_RUN): --generate-metrics exists to read results
        # already on disk, and --submit has produced none yet.
        if (
            run_result is not None
            and run_result.get("submitted_job")
            and os.path.realpath(testing_dir) not in SELECTED_THIS_RUN
        ):
            _report_not_run(
                summary_report,
                test_status,
                subdir,
                # A finished one is no pass either: its output is compared
                # only when it is collected (pre-review of #267).
                "submitted as Slurm job {0}, {1}".format(
                    run_result["submitted_job"],
                    (
                        "no results yet"
                        if run_result.get("job_pending")
                        else "not compared in this run; use --generate-metrics"
                    ),
                ),
            )
            continue
        if (
            LOCAL_RUN
            and run_result is not None
            and os.path.realpath(testing_dir) not in SELECTED_THIS_RUN
        ):
            _report_not_run(
                summary_report,
                test_status,
                subdir,
                "not selected in this run (an older result was ignored)",
            )
            continue

        seen = SLOW_STORAGE_SEEN.get(os.path.realpath(testing_dir))
        if run_result and run_result.get("storage_probe_slow"):
            seen = dict(seen or {})
            for key in storage_probe.ALL_SLOW_MS:
                if run_result.get(key) is not None:
                    seen[key] = max(seen.get(key, 0.0), run_result[key])
        if seen:
            summary_report["slow_storage"].append({subdir: seen})
        if os.path.realpath(testing_dir) in UNPROBED_SEEN or (
            run_result
            and not run_result.get("skipped")
            and not storage_probe.measured(run_result)
        ):
            summary_report["storage_probe_unavailable"].append(subdir)

        # -- a vignette that did not run ----------------------------------
        # No readable run_result.json means nothing about it passed. It used
        # to fall through with every flag still True: a suite that crashed at
        # ex06, and a --test_number run on a fresh clone, reported every
        # vignette it never ran as passing (render-01, 30 Nov 2026).
        # One this invocation selected but that left no result failed to run
        # (run_tests.py stopped before writing it): a failed run, counted in
        # failed_runs and any_tests_failed, like any other.
        if run_result is None:
            test_status["run_succeeded"] = False
            if os.path.realpath(testing_dir) in SELECTED_THIS_RUN:
                print(
                    "\t{0}: FAILED TO RUN, no {1}".format(subdir, RUN_RESULT_FILENAME)
                )
                summary_report["failed_runs"].append(
                    {subdir: {"returncode": None, "detail": "no run result"}}
                )
                summary_report["any_tests_failed"] = True
            else:
                _report_not_run(
                    summary_report,
                    test_status,
                    subdir,
                    "not run: no readable {0}".format(RUN_RESULT_FILENAME),
                )
                continue
            summary_report["test_results"][subdir] = test_status
            continue

        # -- a vignette that declared itself skipped ----------------------
        # Its input is absent by design (the 5.7 GB fetchData.sh download is
        # not in the repository and CI does not pull it), so there is nothing
        # to compare and nothing to record. Reporting it is the whole job:
        # silently passing a vignette that never ran is how a suite starts
        # lying about its coverage. Files that did not come back from
        # --stage-dir are a failure, skip or not.
        if (
            run_result is not None
            and run_result.get("skipped")
            and not suite_failure(run_result)
        ):
            reason = run_result.get("skip_reason", "no reason given")
            print("\t{0}: SKIPPED, {1}".format(subdir, reason))
            test_status["skipped"] = True
            test_status["skip_reason"] = reason
            summary_report["skipped_tests"].append({subdir: reason})
            summary_report["test_results"][subdir] = test_status
            continue

        # -- subprocess exit code -----------------------------------------
        if run_result is not None and not run_result.get("succeeded", False):
            if gpu_exempt:
                print(
                    "\t\tRun failure detected but was expected on a non-GPU "
                    "machine: \n\t\t\t{0}".format(subdir)
                )
            else:
                test_status["run_succeeded"] = False
                failure = {"returncode": run_result.get("returncode")}
                detail = suite_failure(run_result) or run_result.get("error")
                if detail:
                    failure["detail"] = detail
                summary_report["failed_runs"].append({subdir: failure})
                summary_report["any_tests_failed"] = True

        # -- image comparison ---------------------------------------------
        comparison_file = os.path.join(testing_dir, IMAGE_RESULTS_FILENAME)
        if os.path.exists(comparison_file):
            try:
                with open(comparison_file, "r") as handle:
                    comparison_results = json.load(handle)
            except ValueError:
                comparison_results = []

            for result in comparison_results:
                if verify.is_image_failure(result.get("status", "")):
                    if gpu_exempt:
                        continue
                    test_status["image_comparison_passed"] = False
                    summary_report["failed_image_comparisons"].append({subdir: result})
                    summary_report["any_tests_failed"] = True

        # -- numeric comparison -------------------------------------------
        numeric_file = os.path.join(testing_dir, NUMERIC_RESULTS_FILENAME)
        if os.path.exists(numeric_file):
            try:
                with open(numeric_file, "r") as handle:
                    numeric = json.load(handle)
            except ValueError:
                numeric = {"status": "ERROR"}

            if numeric.get("status") not in ("PASS", None):
                if not gpu_exempt:
                    test_status["numeric_comparison_passed"] = False
                    summary_report["failed_numeric_comparisons"].append(
                        {subdir: numeric}
                    )
                    summary_report["any_tests_failed"] = True

        # -- declared CSV extracts ----------------------------------------
        csv_file = os.path.join(testing_dir, CSV_RESULTS_FILENAME)
        if os.path.exists(csv_file):
            try:
                with open(csv_file, "r") as handle:
                    csv_results = json.load(handle)
            except ValueError:
                csv_results = [{"status": "ERROR", "file": CSV_RESULTS_FILENAME}]

            for result in csv_results:
                bad = (
                    result.get("status") not in ("PASS", None)
                    or result.get("mismatches")
                    or result.get("row_count_delta")
                )
                if bad and not gpu_exempt:
                    test_status["csv_comparison_passed"] = False
                    summary_report["failed_csv_comparisons"].append({subdir: result})
                    summary_report["any_tests_failed"] = True

        # -- legacy text comparison ---------------------------------------
        text_comparison_file = os.path.join(testing_dir, TEXT_RESULTS_FILENAME)
        if os.path.exists(text_comparison_file):
            print(
                "\n\n\tOutput comparison file found: {0}".format(text_comparison_file)
            )
            try:
                with open(text_comparison_file, "r") as handle:
                    text_comparison_results = json.load(handle)
            except ValueError:
                text_comparison_results = []

            for result in text_comparison_results:
                if result.get("logs_match") is False:
                    if gpu_exempt:
                        test_status["text_comparison_passed"] = True
                        print(
                            "\t\tTest failure detected but was expected, not "
                            "triggering error: \n\t\t\t{0}".format(subdir)
                        )
                    else:
                        test_status["text_comparison_passed"] = False
                        summary_report["failed_text_comparisons"].append(subdir)
                        print(
                            "\t\tTest failure detected, which was unexpected: "
                            "\n\t\t\t{0}".format(subdir)
                        )
                        summary_report["any_tests_failed"] = True
            print("\t\tFinished output comparison logs.")

        # -- performance --------------------------------------------------
        performance_file = os.path.join(
            testing_dir, "performance_metrics_{0}.json".format(machine_name)
        )
        if not check_performance:
            print(
                "\n\t--no-metrics: this run appended no history, so the "
                "performance gate is skipped rather than comparing two "
                "earlier runs."
            )
        elif LOCAL_RUN and not APPENDED_HISTORIES.get(
            os.path.realpath(performance_file)
        ):
            print(
                "\n\tThis run appended no record, so the performance gate is "
                "skipped rather than comparing two earlier runs."
            )
        elif os.path.exists(performance_file):
            print("\tPerformance file found: {0}".format(performance_file))
            try:
                with open(performance_file, "r") as handle:
                    performance_data = json.load(handle)
            except ValueError:
                performance_data = {}
            # The run judged is the one this invocation appended. Another may
            # have appended to the same file since, on other ranks.
            appended = APPENDED_HISTORIES.get(os.path.realpath(performance_file))
            if appended:
                performance_data = {
                    timestamp: record
                    for timestamp, record in performance_data.items()
                    if timestamp <= appended
                }
            # A --repeat run is judged as one run, by its median: otherwise
            # the gate compares the last repeat with the one before it and
            # drift counts this run's own repeats as its history.
            performance_data = drift.collapse_repeats(performance_data)

            if performance_data:
                formatted_data = [
                    dict({"timestamp": timestamp}, **metrics)
                    for timestamp, metrics in performance_data.items()
                ]
                df = pd.DataFrame(formatted_data).sort_values("timestamp")
                significant_changes = detect_significant_changes(df)

                if significant_changes:
                    if significant_changes.get("Performance_stable") is False:
                        test_status["performance_stable"] = significant_changes
                        summary_report["significant_performance_changes"].append(
                            {subdir: significant_changes}
                        )
                        summary_report["any_tests_failed"] = True
                    else:
                        # A difference between two tool versions rather than a
                        # regression. Recorded so it is visible in the report,
                        # but it does not fail the run: see the docstring on
                        # detect_significant_changes for why.
                        summary_report["version_comparisons"].append(
                            {subdir: significant_changes["version_comparison"]}
                        )

                # Only a record this invocation appended is judged: a vignette
                # outside --test_number, or a --generate-metrics pass, would
                # otherwise report an earlier run's drift as this run's.
                warnings = (
                    drift.check_latest(performance_data, appended) if appended else []
                )
                if warnings:
                    test_status["drift"] = warnings
                    summary_report["drift_warnings"].append({subdir: warnings})
                    for warning in warnings:
                        print("\t\tDRIFT (warning): " + drift.describe(warning))
        else:
            print("\n\tPerformance file not found: {0}".format(performance_file))

        summary_report["test_results"][subdir] = test_status

    if summary_report["drift_warnings"]:
        print(
            "\nDrift warnings (not failures; see Testing/README.md, "
            '"Drift warnings"):'
        )
        for entry in summary_report["drift_warnings"]:
            for subdir, warnings in entry.items():
                for warning in warnings:
                    print("\t{0}: {1}".format(subdir, drift.describe(warning)))

    if summary_report["slow_storage"]:
        print(
            "\nSLOW STORAGE before {0} vignette(s): {1}. Their times may say more "
            "about the file system than the vignettes; consider repeating the "
            "run later.".format(
                len(summary_report["slow_storage"]),
                ", ".join(list(e)[0] for e in summary_report["slow_storage"]),
            )
        )

    summary_report_path = shared_report_path(test_type, args_machine_name)
    token = summary_run_token()
    if token is not None:
        summary_report["summary_run"] = token
    written = [summary_report_path]
    if token is not None:
        # The run's own copy first: if it cannot be written the call stops here,
        # and the shared report never knows more than the copy merged into.
        written.insert(0, run_report_path(summary_report_path, token))
    if merge:
        ran = {os.path.basename(os.path.dirname(t)) for t in SELECTED_THIS_RUN}
        earlier, why_not = report_to_merge_into(summary_report_path, token)
        if why_not is not None:  # main() asked before the vignettes ran
            raise RuntimeError("--merge-summary: " + why_not)
        if not ran:
            # Nothing to add: this run's report stays as it is.
            print(
                "\nThis call ran no vignettes; the earlier report of this run is "
                "unchanged: {0}".format(written[0])
            )
            return earlier
        summary_report = merge_summary(earlier, summary_report, ran)
        print("  merged into the earlier report of this run")
    for path in written:
        write_json_atomic(path, summary_report)
    print("\nSummary report saved at: {0}".format(written[-1]))
    return summary_report


# ---------------------------------------------------------------------------
# Node-local staging
# ---------------------------------------------------------------------------
# Node-local staging (--stage-dir). Shaheen's /scratch was slow to write on
# 7-8 Dec 2026 and most records were held; James chose (9 Dec) to keep
# writing to the shared file system out of a vignette's timing.
#
# The vignette runs from a copy of its own directory on node-local storage:
#   <stage>/vv-run-XXXX/<suite>/<vignette>/   a copy (no output/)
#   <stage>/vv-run-XXXX/<suite>/<sibling>     links to the checkout
#   <stage>/vv-run-XXXX/<top-level entry>     links (data/, Testing/, ...)
# Vignettes find everything from their own directory (script_dir/output,
# script_dir/../../data, the movie beside the script), so everything they
# write lands on the stage and every read of shared data still goes to the
# checkout. Several vignettes (ex02-ex06) write through a fixed
# "<script dir>/output" path and are frozen, so an --output-dir argument
# would not do.
#
# The checkout is not touched while the vignette runs: nothing to reclaim
# after a killed run, no link another run could follow, and each run has a
# directory of its own (re-review of #267, 14 Dec 2026, after CodeRabbit's
# review of the link-based design). Afterwards, outside the timed window,
# every file the run created or changed is copied back. A failed copy keeps
# the stage, says where it is, and fails only that vignette.
STAGE_PREFIX = "vv-run-"
COPY_SUFFIX = ".vv-copy"  # a file being copied back, renamed when complete
# The runner probes write speed into this directory instead of Testing/ when
# staging, so a slow /scratch does not mark a staged run slow.
STAGE_WRITE_ENV = "VV_STAGE_WRITE_DIR"


def check_stage_dir(stage_dir, repo_root):
    """The absolute stage directory, or raise ValueError if it is unsafe.

    A stage inside the repository, or the repository inside the stage,
    would copy the repository into itself or link it into the stage it
    removes afterwards.
    """
    stage = os.path.realpath(stage_dir)
    repo = os.path.realpath(repo_root)
    if os.path.commonpath([stage, repo]) in (stage, repo):
        raise ValueError(
            "--stage-dir {0} overlaps the repository {1}; use node-local "
            "storage outside it, such as /tmp".format(stage, repo)
        )
    others = _others_can_change(stage)
    if others:
        raise ValueError("--stage-dir: {0}".format(others))
    return stage


def _others_can_change(path, must_exist=False):
    """Why another user could swap what is under `path` (a resolved path), or
    None. Who may write to a directory may rename what is in it, whoever owns
    that, unless the directory is sticky; and the vignette's script runs from
    the stage. So it, and each directory above it, must be ours or the
    system's, and writable by nobody else or sticky, as /tmp is
    (/security-review of #267).

    From the top down: below a directory that has passed, nobody else can
    replace what is ours or the system's, so each answer stays true. What is
    missing is not judged, unless must_exist: then it is no answer, and so a
    refusal."""
    if not hasattr(os, "geteuid"):
        return None
    parts = [part for part in path.split(os.sep) if part]
    here = os.sep
    system = os.lstat(here)
    for depth in range(len(parts) + 1):
        if depth:
            here = os.path.join(here, parts[depth - 1])
        try:
            st = os.lstat(here)
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) and not must_exist:
                return None
            return "cannot tell who may write to {0}: {1}".format(here, exc)
        if not stat.S_ISDIR(st.st_mode):
            return "{0} is not a directory".format(here)
        # Where a user namespace maps root to nobody, "/" is nobody's, and so
        # is everything of every other user: that owner is the system's only
        # where nobody but root can make a directory.
        users, groups = {0}, {0}
        if depth < 2:
            users.add(system.st_uid)
            groups.add(system.st_gid)
        if st.st_uid != os.geteuid() and st.st_uid not in users:
            return (
                "{0} belongs to another user, who could replace the run's "
                "files".format(here)
            )
        shared = st.st_mode & stat.S_IWOTH or (
            st.st_mode & stat.S_IWGRP and st.st_gid not in groups
        )
        if shared and not st.st_mode & stat.S_ISVTX:
            return (
                "others can write to {0} and could replace the run's files; "
                "use /tmp, or chmod go-w it".format(here)
            )
    return None


def _linked_dirs(root, dirs):
    """The names in `dirs` that are links. os.walk lists a link to a directory
    among the directories and never enters it, so whoever wants the files must
    take these too (/code-review of #267: output/latest was lost)."""
    return [name for name in dirs if os.path.islink(os.path.join(root, name))]


def _snapshot(run_dir):
    """{relative path: (size, mtime_ns)} of every file and link under run_dir."""
    files = {}

    def unreadable(exc):
        raise exc

    for root, dirs, names in os.walk(run_dir, onerror=unreadable):
        for name in names + _linked_dirs(root, dirs):
            path = os.path.join(root, name)
            st = os.lstat(path)
            files[os.path.relpath(path, run_dir)] = (st.st_size, st.st_mtime_ns)
    return files


def _copy_ignore(top):
    """What not to copy: output/ (the run makes its own), what a submission set
    aside, bytecode, and the movies of earlier runs at the vignette's top level."""

    def ignore(directory, names):
        skip = {n for n in names if n == "__pycache__" or n.endswith(ASIDE)}
        if os.path.abspath(directory) == top:
            skip |= {n for n in names if n == "output" or n.endswith(".mp4")}
        return skip

    return ignore


def _remove_stage(stage):
    """Remove one run's stage. A read-only directory of the checkout was
    copied with its mode, and nothing in it can be removed until that goes."""

    def make_writable(function, path, _):
        parent = os.path.dirname(path)
        if function in (os.unlink, os.rmdir) and path != stage:
            with contextlib.suppress(OSError):
                os.chmod(parent, 0o700)
                function(path)

    shutil.rmtree(stage, onerror=make_writable)


def stage_copy(test_dir, stage_root):
    """Make this run's directory on the stage; return (run_dir, snapshot).

    Raises on any failure, having removed what it made: the checkout is
    never changed.
    """
    test_dir = os.path.abspath(test_dir)
    suite_dir = os.path.dirname(test_dir)
    repo = os.path.dirname(suite_dir)
    suite, vignette = os.path.basename(suite_dir), os.path.basename(test_dir)
    # Judged at the start of the suite and again here, before and after it is
    # made: somebody else may have put a directory or a link in its place, even
    # one to this checkout (CodeRabbit on #267). What is judged is what is used.
    check_stage_dir(stage_root, repo)
    os.makedirs(stage_root, mode=0o700, exist_ok=True)
    stage_root = check_stage_dir(stage_root, repo)
    others = _others_can_change(stage_root, must_exist=True)
    if others:
        raise ValueError(others)
    stage = tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=stage_root)
    try:
        for name in os.listdir(repo):
            if name not in (".git", suite):
                os.symlink(os.path.join(repo, name), os.path.join(stage, name))
        os.mkdir(os.path.join(stage, suite))
        for name in os.listdir(suite_dir):
            if name != vignette:
                os.symlink(
                    os.path.join(suite_dir, name), os.path.join(stage, suite, name)
                )
        run_dir = os.path.join(stage, suite, vignette)
        shutil.copytree(test_dir, run_dir, symlinks=True, ignore=_copy_ignore(test_dir))
        return run_dir, _snapshot(run_dir)
    except BaseException:
        _remove_stage(stage)
        raise


def _without_dotdot(path):
    """The absolute path without "..", naming the same place: ".." is the
    parent of what stands before it once links are followed, which normpath
    does not do ("current/.." where `current` is a link; CodeRabbit on #267).
    Links with no ".." after them stay in the path."""
    here = os.sep
    for part in path.split(os.sep):
        if part == os.pardir:
            here = os.path.dirname(os.path.realpath(here))
        elif part not in ("", os.curdir):
            here = os.path.join(here, part)
    return here


def _copy_file_back(src, dst, stage=None, repo=None):
    """Copy one file or link over dst, which is whole at every moment: the
    old file or the new one. A link to an absolute path in the stage is
    pointed at the same place in the checkout: the stage is removed next."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = None
    try:
        if os.path.islink(src):
            part = dst + "." + uuid.uuid4().hex[:8] + COPY_SUFFIX
            target = os.readlink(src)
            inside = os.path.join(stage, "") if stage else None
            if inside and (target + os.sep).startswith(inside):
                # Any other link is copied as it is.
                target = _without_dotdot(target)  # it may climb out with ".."
                for top in (stage, os.path.realpath(stage)):
                    if (target + os.sep).startswith(os.path.join(top, "")):
                        target = os.path.join(repo, os.path.relpath(target, top))
                        break
            os.symlink(target, part)
        else:
            # A part file of its own: another copy back into this checkout
            # never renames or removes it (CodeRabbit on #267).
            fd, part = tempfile.mkstemp(
                dir=os.path.dirname(dst),
                prefix=os.path.basename(dst) + ".",
                suffix=COPY_SUFFIX,
            )
            os.close(fd)
            shutil.copy2(src, part, follow_symlinks=False)
        os.replace(part, dst)
    except OSError:
        if part is not None:
            with contextlib.suppress(OSError):
                os.remove(part)
        raise


def copy_back(run_dir, test_dir, snapshot):
    """Copy every file the run created or changed back to the checkout,
    outside the timed run; remove the run's stage when all of it arrived.

    The runner's verdict (run_result.json) comes last, and only when every
    other file arrived: a suite killed part way must not leave "succeeded"
    beside half the frames (pre-review of #267).

    Never raises; returns the problems. With a problem the stage is kept,
    because files are still only there.
    """
    result_file = os.path.join("Testing", RUN_RESULT_FILENAME)
    result_changed = False
    stage = os.path.dirname(os.path.dirname(run_dir))
    repo = os.path.dirname(os.path.dirname(os.path.abspath(test_dir)))
    copied, failed = 0, []

    def unreadable(exc):
        # os.walk skips a directory it cannot list unless told: its files
        # would be lost with the stage (CodeRabbit on #267).
        failed.append(
            "{0} ({1})".format(
                os.path.relpath(getattr(exc, "filename", None) or run_dir, run_dir), exc
            )
        )

    try:
        for root, dirs, names in os.walk(run_dir, onerror=unreadable):
            rel_root = os.path.relpath(root, run_dir)
            links = _linked_dirs(root, dirs)
            for name in list(dirs):
                # An empty directory the run made (output/ with no frames).
                rel = os.path.normpath(os.path.join(rel_root, name))
                if name not in links:
                    if rel != "output" and os.path.islink(os.path.join(test_dir, rel)):
                        # The run put a directory where the checkout has a
                        # link: its files would land wherever that points.
                        # (output/ may be linked to a bigger disk by hand.)
                        failed.append("{0} (a link in the checkout)".format(rel))
                        dirs.remove(name)
                        continue
                    try:
                        os.makedirs(os.path.join(test_dir, rel), exist_ok=True)
                    except OSError as exc:
                        failed.append("{0} ({1})".format(rel, exc))
            for name in names + links:
                src = os.path.join(root, name)
                rel = os.path.normpath(os.path.join(rel_root, name))
                st = os.lstat(src)
                if snapshot.get(rel) == (st.st_size, st.st_mtime_ns):
                    continue  # as copied in
                if rel == result_file:
                    result_changed = True
                    continue
                try:
                    _copy_file_back(src, os.path.join(test_dir, rel), stage, repo)
                    copied += 1
                except OSError as exc:
                    failed.append("{0} ({1})".format(rel, exc))
        if result_changed and not failed:
            try:
                _copy_file_back(
                    os.path.join(run_dir, result_file),
                    os.path.join(test_dir, result_file),
                )
                copied += 1
            except OSError as exc:
                failed.append("{0} ({1})".format(result_file, exc))
    except Exception as exc:  # noqa: BLE001 - one vignette's failure, not the suite's
        failed.append("the stage could not be read: {0}".format(exc))
    if failed:
        problem = (
            "{0} file(s) could not be copied back from {1}, first {2}; they are "
            "still there".format(len(failed), run_dir, failed[0])
        )
        _say("  STAGING: kept {0}; {1}".format(stage, problem))
        return [problem]
    _remove_stage(stage)
    return []


@contextlib.contextmanager
def _stops_held():
    """Hold SIGTERM, SIGHUP and SIGINT until the block ends: a stop that arrives
    while copying back would leave part of the files and a part file in the
    checkout, with nothing recorded (pre-review of #267). A held signal is
    raised again when the block ends, to the handler that was there.

    Handlers, not pthread_sigmask: the suite has other threads (numerical
    libraries), and a signal blocked in this one is delivered to them.
    """
    import signal
    import threading

    if threading.current_thread() is not threading.main_thread():
        yield  # only the main thread may set handlers
        return
    held = []
    # A signal that was ignored stays ignored: holding it would re-raise it
    # to nothing in place of one that mattered (pre-review of #267: job
    # scripts start the suite with "&", which ignores SIGINT).
    before = {
        n: signal.getsignal(n)
        for n in _stop_signals() + (signal.SIGINT,)
        # None: a handler set outside Python, which cannot be put back.
        if signal.getsignal(n) not in (signal.SIG_IGN, None)
    }

    def hold(signum, frame):
        _drop_lost_output(signum)
        held.append(signum)

    for n in before:
        signal.signal(n, hold)
    try:
        yield
    finally:
        for n, handler in before.items():
            signal.signal(n, handler)
        if held:
            signal.raise_signal(held[0])


@contextlib.contextmanager
def _one_stop_raises():
    """Within this block only the first SIGINT, SIGTERM or SIGHUP raises, as
    its handler does; later ones are only counted, so none can cut short the
    stop that the first began. Yields the list of those that came. In place
    before the first arrives: handlers set when it is caught come too late for
    a second one right behind it (review of #269: within 0.2 ms)."""
    import signal
    import threading

    stops, over = [], []
    if threading.current_thread() is not threading.main_thread():
        yield stops  # only the main thread may set handlers
        return
    before = {
        n: signal.getsignal(n)
        for n in _stop_signals() + (signal.SIGINT,)
        if callable(signal.getsignal(n))
    }

    def stop(signum, frame):
        # Counted before anything else: a stop that arrives in here then does
        # not raise. Raised in a finalizer that _drop_lost_output sets off, it
        # was discarded, and this one was not raised either.
        first = not stops
        stops.append(signum)
        _drop_lost_output(signum)
        if first or over:
            before[signum](signum, frame)

    try:
        for n in before:
            signal.signal(n, stop)
        yield stops
    finally:
        over.append(True)  # a stop that cuts this short leaves no deaf handler
        for n, handler in before.items():
            if signal.getsignal(n) != signal.SIG_IGN:  # as _raise_on_stop left it
                signal.signal(n, handler)


NOT_ALL_BACK = "the files the run wrote did not all come back from the stage"


@contextlib.contextmanager
def staged_run(test_dir, args, problems, on_ready=None, keep=None):
    """The directory to run the vignette from: test_dir itself, or with
    --stage-dir a copy on the stage, copied back when the block ends.

    Yields None when the run must not start; the reason is in `problems`. A
    copy that could not be made leaves the checkout unchanged. on_ready() runs
    once the run can start (clearing the checkout's old output), so a failed
    setup leaves that output alone (CodeRabbit on #267); a reason it returns
    stops the run before it starts, with some of that output perhaps gone. The
    caller starts and stops its clock inside the block: copying in and back is not the
    vignette's time. Problems copying back are appended to `problems`; they
    never replace an exception the block raised. A reason the caller
    appends to `keep` (processes that may still write) keeps the stage and
    copies nothing back.
    """
    stage_root = getattr(args, "stage_dir", None)
    if not stage_root:
        refused = on_ready() if on_ready is not None else None
        if refused:
            problems.append(refused)
        yield None if refused else test_dir
        return
    try:
        run_dir, snapshot = stage_copy(test_dir, stage_root)
    except Exception as exc:  # noqa: BLE001 - one vignette's failure, not the suite's
        problems.append(
            "staging could not be set up in {0}: {1}".format(stage_root, exc)
        )
        yield None
        return
    if on_ready is not None:
        refused = True
        try:
            refused = on_ready()
        finally:
            if refused:
                _remove_stage(os.path.dirname(os.path.dirname(run_dir)))
        if refused:
            problems.append(refused)
            yield None
            return
    before = os.environ.get(STAGE_WRITE_ENV)
    left_running = None
    # A problem until the copy back has returned, so whatever cuts it short
    # leaves it standing (pre-review of #267: a print that raised did not).
    problems.append(NOT_ALL_BACK)
    # The copy's Testing/ (the runner's own directory, there before the
    # probe runs; output/ is made by the vignette later).
    os.environ[STAGE_WRITE_ENV] = os.path.join(run_dir, "Testing")
    try:
        yield run_dir
    except BaseException as exc:
        left_running = getattr(exc, LEFT_RUNNING, None)
        raise
    finally:
        # Stops are held from here on, not only during the copy back: one
        # that landed before it would skip it with nothing recorded
        # (pre-review of #267).
        with _stops_held():
            if not left_running and keep:
                left_running = "; ".join(keep)
            if before is None:
                os.environ.pop(STAGE_WRITE_ENV, None)
            else:
                os.environ[STAGE_WRITE_ENV] = before
            if left_running:
                # Its files may still be changing: copy nothing, keep them all.
                stage = os.path.dirname(os.path.dirname(run_dir))
                problem = "{0}; nothing was copied back, the files are in {1}".format(
                    left_running, stage
                )
                problems.append(problem)
                _say("  STAGING: kept {0}; {1}".format(stage, problem))
            else:
                problems.extend(copy_back(run_dir, test_dir, snapshot))
            problems.remove(NOT_ALL_BACK)


def _launcher(args):
    """The launcher the run uses, as run_tests.py chooses it (CodeRabbit on
    #267: one selection, not a second guess). VisIt: "slurm" when its
    engine goes through Slurm (--machine is not local), "mpirun" for a
    local parallel engine, else "none". ParaView with a --machine that is
    not local is taken to go through Slurm whatever its launcher: the
    runner may pick another, and this errs on the safe side."""
    machine = getattr(args, "machine", "local")
    if str(getattr(args, "test_type", "")).lower() == "visit":
        if machine != "local":
            return "slurm"
        # -np without -l: VisIt's bundled mpirun (pre-review of #267).
        return "mpirun" if getattr(args, "ranks", 1) > 1 else "none"
    if machine != "local":
        return "slurm"
    from run_tests import paraview_launcher

    return paraview_launcher(
        argparse.Namespace(
            launcher=getattr(args, "launcher", "auto"),
            ranks=getattr(args, "ranks", 1),
        )
    )


def ranks_outside_group(args):
    """Whether a launcher starts the vignette's ranks outside the runner's
    process group: srun's are slurmstepd's children, and Open MPI gives each
    of its own a group (pre-review of #267: two ranks were still writing
    after a timed-out mpirun run's stage had been removed). An in situ run is
    in a session of its own whatever starts its ranks (run_tests._stop_group)."""
    if is_insitu(getattr(args, "test_type", None)):
        return True
    return _launcher(args) in ("slurm", "srun", "mpirun", "mpiexec")


# What --vignette-arg must not set for a staged run: the suite judges the
# placement by the first three as it was given them, and the last one given
# would win; the other two would take the output past the stage.
STAGE_FIXED_ARGS = ("machine", "ranks", "nodes", "output_dir", "testing_dir")


def stage_args_overridden(vignette_args):
    """The STAGE_FIXED_ARGS that --vignette-arg sets, as flags. Read with the
    vignettes' own parser, so "--rank=2" or "--ranks" "2" is not missed
    (CodeRabbit on #267: --machine=shaheen there sent VisIt's engine to
    another node, and --ranks=2 started one that nothing waited for)."""
    parser = vignette_common.build_parser("vignette", "either")
    for action in parser._actions:
        action.default = argparse.SUPPRESS
        action.type = action.choices = None  # a bad value is the vignette's error
    given, _ = parser.parse_known_args(
        [arg for arg in vignette_args if arg not in ("-h", "--help")]
    )
    return ["--" + n.replace("_", "-") for n in STAGE_FIXED_ARGS if hasattr(given, n)]


def _job_nodes(environ):
    """How many nodes the Slurm job has; 1 when nothing says."""
    nodes = environ.get("SLURM_JOB_NUM_NODES") or environ.get("SLURM_NNODES") or "1"
    return int(nodes) if nodes.isdigit() else 1


def stage_may_leave_this_node(args, environ=None):
    """Why the vignette might run on another node than this one, or None.

    Only on a node of a one-node allocation (SLURMD_NODENAME is set by
    slurmd for a batch script or srun step, not in a salloc shell on a
    login node) do srun and cluster launchers stay here.
    """
    environ = os.environ if environ is None else environ
    launcher = _launcher(args)
    if launcher in ("mpirun", "mpiexec"):
        # mpirun takes its hosts from the allocation (Open MPI reads Slurm's)
        # and, without a host list, puts ranks on its other nodes, where the
        # stage is not (CodeRabbit on #267); from a salloc shell on a login
        # node, on the job's node, which is not this one (pre-review).
        if environ.get("SLURM_JOB_ID") and not environ.get("SLURMD_NODENAME"):
            return (
                "{0} in a job would start its ranks on the job's nodes, so the "
                "suite must run on the job's node (in the batch script or an "
                "srun step)".format(launcher)
            )
        if getattr(args, "nodes", 1) > 1 or _job_nodes(environ) > 1:
            return (
                "{0} on {1} ranks may place some on the job's other nodes, "
                "where the stage is not".format(launcher, getattr(args, "ranks", 1))
            )
        return None
    if launcher not in ("slurm", "srun"):
        return None
    if not environ.get("SLURMD_NODENAME"):
        return (
            "with --machine {0} --launcher {1} the vignette would run through "
            "Slurm, so the suite must run on the job's node (in the batch "
            "script or an srun step)".format(args.machine, args.launcher)
        )
    if _job_nodes(environ) > 1:
        return "the job has {0} nodes; srun may pick another".format(
            _job_nodes(environ)
        )
    return None


def _stop_signals():
    """The signals that stop the suite from outside: SIGTERM (scancel, the
    time limit) and, where there is one, SIGHUP (the terminal closed or the
    SSH connection dropped)."""
    import signal

    return tuple(
        getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name)
    )


def _drop_lost_output(signum):
    """After SIGHUP the terminal, or the pipe to a program that got SIGHUP
    too, is gone, and a print to it would raise in the middle of the clean
    up: send what follows nowhere. Output to a file is kept."""
    import signal

    if signum != getattr(signal, "SIGHUP", None):
        return
    for name in ("stdout", "stderr"):
        try:
            if not stat.S_ISREG(os.fstat(getattr(sys, name).fileno()).st_mode):
                setattr(sys, name, open(os.devnull, "w"))
        except (OSError, ValueError, AttributeError):
            pass  # not a real file: a test's buffer


def _raise_on_stop(signum, frame):
    """scancel and the time limit send SIGTERM, a closed terminal SIGHUP;
    Python would otherwise exit without running finally blocks, and so
    without stopping the vignette (in a session of its own, it no longer
    gets the terminal's SIGHUP itself) or copying output back.

    Once: Slurm and the job script's run_suite both send one, and a second
    SystemExit inside the stop or the copy back would cut it off.
    """
    import signal

    for n in _stop_signals():
        signal.signal(n, signal.SIG_IGN)
    _drop_lost_output(signum)
    raise SystemExit(128 + signum)


def install_stop_handlers():
    import signal
    import threading

    if threading.current_thread() is threading.main_thread():
        for n in _stop_signals():
            # Ignored: started under nohup, to outlive the terminal.
            if n == signal.SIGTERM or signal.getsignal(n) != signal.SIG_IGN:
                signal.signal(n, _raise_on_stop)


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------
def _only_nfs_placeholders(path):
    """Whether nothing is left at path but what NFS keeps in place of a deleted
    file that is still open somewhere: ".nfs" and a number, which goes by itself
    and is nobody's output (/code-review of #267)."""
    if os.path.basename(path).startswith(".nfs"):
        return True
    if os.path.islink(path) or not os.path.isdir(path):
        return not os.path.lexists(path)
    unreadable = []
    names = [
        name
        for root, dirs, files in os.walk(path, onerror=unreadable.append)
        for name in files + _linked_dirs(root, dirs)
    ]
    return not unreadable and all(name.startswith(".nfs") for name in names)


WINDOWS_HOLD = 5  # seconds a file held open gets to be let go


def clear_output_directory(test_dir):
    """Empty a vignette's output/ so a run starts from nothing.

    Never touches Testing/, which holds the blessed baselines and the
    committed metric history. Returns why something is still there, or None:
    the run would be judged, or blessed, by it (pre-review of #267).
    """
    output_dir = os.path.join(test_dir, "output")
    if not os.path.isdir(output_dir):
        return None
    # Windows removes no file that a program still holds open (a virus scanner,
    # the last run's process as it ends): give that a moment.
    deadline = time.time() + (WINDOWS_HOLD if os.name == "nt" else 0)
    left = _clear_once(output_dir)
    while left and time.time() < deadline:
        time.sleep(0.5)
        left = _clear_once(output_dir)
    return left


def _clear_once(output_dir):
    """One pass of clear_output_directory."""
    removed, left = 0, None
    try:
        names = os.listdir(output_dir)
    except OSError as exc:
        return "an earlier run's {0} cannot be read: {1}".format(output_dir, exc)
    for name in names:
        path = os.path.join(output_dir, name)
        errors = []
        if os.path.isdir(path) and not os.path.islink(path):
            # Past what cannot be removed, to the rest.
            shutil.rmtree(path, onerror=lambda *at: errors.append(at[2][1]))
        else:
            try:
                os.remove(path)
            except OSError as exc:
                errors.append(exc)
        if not errors:
            removed += 1
        elif not _only_nfs_placeholders(path):
            left = left or (
                "an earlier run's {0} cannot be removed, and would be judged as "
                "this run's: {1}".format(path, errors[0])
            )
    if removed:
        print("  cleared {0} file(s) from output/".format(removed))
    return left


def clean_test_files(test_directory):
    """Remove generated files from a Testing directory."""
    files_to_clean = [
        IMAGE_RESULTS_FILENAME,
        TEXT_RESULTS_FILENAME,
        NUMERIC_RESULTS_FILENAME,
        CSV_RESULTS_FILENAME,
        BASELINE_SOURCE_FILENAME,
        RUN_RESULT_FILENAME,
        "output.log",
        "error.log",
        "*_results.json",
        "*" + ASIDE,
        "execution_time_*.png",
        "cpu_usage_*.png",
        "memory_usage_*.png",
        "*_summary_report.json",
        "*_summary_report.*.json",
        "*_summary_report.*.tmp",
        "visitlog.py",
    ]

    for filename in files_to_clean:
        for file_path in glob.glob(os.path.join(test_directory, filename)):
            # Never delete anything under Baseline/ -- blessed baselines are
            # inputs to the test, not products of it.
            if "Baseline" in os.path.normpath(file_path).split(os.sep):
                continue
            if os.path.isfile(file_path):
                os.remove(file_path)
                print("Removed: {0}".format(file_path))


def clean_tests(test_directory, example_dirs, args):
    """Clean every vignette's Testing directory, plus the suite directory.
    Returns the vignettes left as they are: without its note, a job at work
    could not be collected, and the next run would not be held back."""
    left = []
    for test_dir in example_dirs:
        print("Cleaning {0}...".format(test_dir))
        testing_dir = os.path.join(test_directory, test_dir, "Testing")
        in_the_way = job_in_the_way(testing_dir)
        if in_the_way:
            print("  NOT CLEANED: {0}".format(in_the_way))
            left.append(test_dir)
            continue
        clean_test_files(testing_dir)
        print("Clean-up of {0} complete.\n".format(testing_dir))

    main_testing_dir = os.path.dirname(os.path.abspath(__file__))
    clean_test_files(main_testing_dir)
    print("Clean-up of {0} complete.".format(main_testing_dir))
    return left


# ---------------------------------------------------------------------------
# Per-test driver
# ---------------------------------------------------------------------------
def _stop_reason(exc):
    """How a run was stopped, for its result file."""
    if isinstance(exc, KeyboardInterrupt):
        return "Ctrl-C"
    if isinstance(exc, SystemExit) and isinstance(exc.code, int) and exc.code > 128:
        import signal

        try:
            return "{0}".format(signal.Signals(exc.code - 128).name)
        except ValueError:
            return "exit {0}".format(exc.code)
    return "{0}: {1}".format(type(exc).__name__, exc)


def _in_checkout(run_result, run_dir, test_dir):
    """run_result with paths into the stage's run directory moved to the
    checkout, where the files are now."""
    if not isinstance(run_result, dict):
        return run_result
    moved = dict(run_result)
    prefix = os.path.join(run_dir, "")
    for key in ("stdout_log", "stderr_log"):
        value = moved.get(key)
        if isinstance(value, str) and value.startswith(prefix):
            moved[key] = os.path.join(
                os.path.abspath(test_dir), os.path.relpath(value, run_dir)
            )
    if isinstance(moved.get("error"), str):  # "... See <run_dir>/Testing/error.log"
        moved["error"] = moved["error"].replace(
            prefix, os.path.join(os.path.abspath(test_dir), "")
        )
    return moved


def run_test(test_dir, dir_name, args):
    """Run, compare, and record one vignette."""
    print("\n\nRunning {0}".format(test_dir))

    testing_dir = os.path.join(test_dir, "Testing")
    os.makedirs(testing_dir, exist_ok=True)
    # Only a local run is expected to leave a run result now: a submitted job
    # runs later, on the cluster (CodeRabbit on #213).
    if not args.submit:
        SELECTED_THIS_RUN.add(os.path.realpath(testing_dir))
    JUDGED.pop(os.path.realpath(testing_dir), None)

    in_the_way = None
    if not args.generate_metrics:
        in_the_way = REFUSED_HERE.get(os.path.realpath(testing_dir)) or job_in_the_way(
            testing_dir
        )
    if in_the_way and args.submit:
        print("  NOT SUBMITTED: {0}".format(in_the_way))
        NOT_SUBMITTED.append(dir_name)
        return
    if in_the_way:
        # In memory only: the job's note stays on disk, to collect it by.
        print("  NOT RUN: {0}".format(in_the_way))
        REFUSED_HERE[os.path.realpath(testing_dir)] = in_the_way
        JUDGED[os.path.realpath(testing_dir)] = {
            "succeeded": False,
            "returncode": None,
            "suite_error": "not run: {0}".format(in_the_way),
        }
        forget_comparisons(testing_dir)
        return

    if args.submit:
        print("Submitting {0} to cluster.".format(dir_name))
        # Submission scripts are named by the exNN prefix, not the full
        # directory name: ex07_ibex_runScript.sbat, not
        # ex07_pvScaling_ibex_runScript.sbat. The original built the latter
        # and so never found a script to submit.
        prefix_match = VIGNETTE_DIR_RE.match(dir_name)
        prefix = "ex{0}".format(prefix_match.group(1)) if prefix_match else dir_name
        script = "{0}_{1}_runScript.sbat".format(
            prefix, "shaheen" if args.machine == "shaheen" else "ibex"
        )
        # Not read_run_result: what it says of a waiting job is true only now.
        earlier = _saved_result(testing_dir)
        ended = _result_time(testing_dir)
        moved = []
        try:
            _set_aside(_earlier_output(testing_dir), moved)
        except BaseException as exc:  # a stop too: no job, nothing changed
            _put_back(moved)
            if not isinstance(exc, OSError):
                raise
            print(
                "  NOT SUBMITTED: an earlier run's output cannot be moved out of "
                "the job's way: {0}".format(exc)
            )
            NOT_SUBMITTED.append(dir_name)
            return
        # The note comes before the job: one that Slurm has accepted cannot be
        # collected without it, whatever stops this process or fills the disk
        # in between (CodeRabbit on #267). It replaces the old result, which
        # must not vouch for the job's output (pre-review of #267).
        note = {
            "submitted_job": JOB_NUMBER_UNKNOWN,
            "succeeded": False,
            "returncode": None,
        }
        noted = write_run_result_file(testing_dir, note)
        job_id = submit_cluster_test(test_dir, script) if noted else None
        if not job_id:  # nothing has changed: put the old result back
            NOT_SUBMITTED.append(dir_name)
            _put_back(moved)
            UNWRITTEN_RESULTS.pop(os.path.realpath(testing_dir), None)
            if earlier is None:
                forget_run_result(testing_dir)
            else:
                write_run_result_file(testing_dir, earlier)
                _set_result_time(testing_dir, ended)
        if not noted:
            print("  NOT SUBMITTED: its job could not be collected afterwards")
        if job_id:
            write_run_result_file(testing_dir, dict(note, submitted_job=job_id))
            # They are about the output the job replaces.
            forget_comparisons(testing_dir)
        if job_id == JOB_UNCLEAR:
            NOT_SUBMITTED.append(dir_name)
            print(
                "  sbatch failed, but Slurm may have taken the job: look for it "
                "with squeue. If it is there, collect it with --generate-metrics "
                "as usual; if not, remove {0} and submit again. An earlier run's "
                "output stays in *{1} until then.".format(
                    os.path.join(testing_dir, RUN_RESULT_FILENAME), ASIDE
                )
            )
        elif job_id:
            for path in moved:
                try:
                    _remove(path + ASIDE)
                except OSError as exc:  # harmless to this job
                    print("  could not remove {0}{1}: {2}".format(path, ASIDE, exc))
            print(
                "Submitted job {0}. Comparison is skipped for submitted jobs; "
                "re-run with --generate-metrics once the job completes.".format(job_id)
            )
        return

    pending_record = None
    run_result = None
    if args.generate_metrics:
        judged = judge_saved_run(testing_dir)
        if judged is not None and judged.get("job_pending"):
            # The output here is an earlier run's, or half this job's.
            print("  nothing compared: {0}".format(suite_failure(judged)))
            forget_comparisons(testing_dir)
            return
    else:
        # Start from an empty output/ every time.
        #
        # This was a documented instruction ("clear output/ before a blessing
        # run") and instructions are not a mechanism. Two real failures came
        # out of not doing it: ex12 counted files a previous run had left
        # behind and reported the wrong extract count, and --bless will
        # happily record a stale image from an earlier run as the baseline for
        # this one, which is the worst possible thing for a regression suite
        # to do quietly.
        #
        # Only when we are actually about to run the vignette. --generate-metrics
        # exists precisely to work from outputs already on disk, and --submit
        # has not produced any yet. Staged, only once the stage is set up, so
        # a failed setup leaves the last run's output (CodeRabbit on #267).
        #
        # Not an in situ vignette's: output/ is run_local.sh's, whose lock says
        # when another sweep is writing there. It replaces each run directory
        # itself, and run_tests.py reads nothing an earlier run left.
        print("Running {0} locally.".format(dir_name))
        repo_before = repo_state()
        staging_problems, keep = [], []
        run_dir, finished = None, False

        def clear_old_run():
            cannot = cannot_forget_result(testing_dir)
            if cannot or is_insitu(args.test_type):
                return cannot
            return clear_output_directory(test_dir)

        try:
            with staged_run(
                test_dir,
                args,
                staging_problems,
                on_ready=clear_old_run,
                keep=keep,
            ) as run_dir:
                rusage_before = child_rusage_snapshot()
                start_time = time.time()
                if run_dir is None:
                    # The run could not be set up, or the old output not cleared.
                    run_result = {
                        "succeeded": False,
                        "returncode": None,
                        "timed_out": False,
                    }
                else:
                    run_result = run_local_test(
                        test_dir,
                        args,
                        run_dir,
                        keep=keep if run_dir != test_dir else None,
                    )
                    finished = True
                end_time = time.time()
                if isinstance(run_result, dict):
                    end_time = run_result.pop("runner_ended_at", end_time)
        except BaseException as exc:
            stop = isinstance(exc, (KeyboardInterrupt, SystemExit))
            if stop and finished and not staging_problems:
                # The stop came after the run, and its files all came back
                # (a stop during the copy back is held until it ends): the
                # result stands (pre-review of #267).
                if run_dir not in (None, test_dir):
                    write_run_result_file(
                        testing_dir, _in_checkout(run_result, run_dir, test_dir)
                    )
                raise
            # Stopped (SIGTERM, Ctrl-C): record it before the stop goes on,
            # or an earlier run's result would be read as this one's
            # (CodeRabbit on #267).
            stopped = dict(run_result or {})
            stopped["succeeded"] = False
            if stop:
                stopped["interrupted"] = _stop_reason(exc)
                cause = exc.__context__
                if cause is not None and not isinstance(
                    cause, (KeyboardInterrupt, SystemExit)
                ):
                    # A held stop raised over the suite's own error
                    # (/code-review of #267): keep both.
                    stopped["suite_error"] = "{0}: {1}".format(
                        type(cause).__name__, cause
                    )
            else:  # the suite's own error, not a stop (/code-review of #267)
                stopped["suite_error"] = "{0}: {1}".format(type(exc).__name__, exc)
            if staging_problems:
                stopped["staging_error"] = "; ".join(staging_problems)
            write_run_result_file(testing_dir, stopped)
            raise
        if (
            run_result
            and not run_result.get("skipped")
            and not storage_probe.measured(run_result)
        ):
            UNPROBED_SEEN.add(os.path.realpath(testing_dir))
        if run_result and run_result.get("storage_probe_slow"):
            seen = SLOW_STORAGE_SEEN.setdefault(os.path.realpath(testing_dir), {})
            for key in storage_probe.ALL_SLOW_MS:
                if run_result.get(key) is not None:
                    seen[key] = max(seen.get(key, 0.0), run_result[key])
        if run_dir not in (None, test_dir) and not staging_problems:
            # The logs came back with the rest: point at them, not at the
            # stage, which is gone (CodeRabbit on #267).
            run_result = _in_checkout(run_result, run_dir, test_dir)
            write_run_result_file(testing_dir, run_result)

        if staging_problems:
            # Output that did not come back cannot be compared or kept, and a
            # run that never started has nothing to record: this vignette
            # fails, the rest of the suite runs on.
            run_result = dict(run_result or {})
            run_result["succeeded"] = False
            why = "; ".join(staging_problems)
            run_result["staging_error" if args.stage_dir else "suite_error"] = why
            write_run_result_file(testing_dir, run_result)
            # Nothing is compared, blessed or recorded: the output is not all
            # here, and the checkout's Testing/ may be what failed. The last
            # run's comparison files go, so none is read as this run's
            # (CodeRabbit on #267).
            forget_comparisons(testing_dir)
            if run_dir is None:
                print("  NOT RUN: {0}".format(why))
            else:
                print(
                    "  staging failed, so nothing was compared, blessed or "
                    "appended to the history: {0}".format(why)
                )
            return
        metrics = gather_metrics(
            dir_name, start_time, end_time, run_result=run_result, before=rusage_before
        )
        if isinstance(run_result, dict) and run_result.get("insitu") is not None:
            # One entry per variant (run_tests.insitu_entries, #184).
            metrics["insitu"] = run_result["insitu"]
        if getattr(args, "stage_dir", None):
            # Output and logs went to node-local storage during this run.
            metrics["output_staged"] = True
        if suite_failure(run_result):
            # Not a measurement (RUNBOOK section 6): the verdict stays in
            # run_result.json and the summary; the figures stay out of the
            # history the gate compares with (CodeRabbit on #267).
            print(
                "  the suite failed this run, so nothing was appended to the "
                "history: {0}".format(suite_failure(run_result))
            )
        elif isinstance(run_result, dict) and run_result.get("skipped"):
            # The vignette stopped before doing any work, so its wall time and
            # peak memory describe the check that found the input missing.
            # Appending that would put a 0.3 s record in the middle of a
            # history of 200 s ones and the gate would call the next real run
            # a regression.
            print(
                "  skipped, so nothing was appended to the history: {0}".format(
                    run_result.get("skip_reason", "no reason given")
                )
            )
        elif args.write_metrics:
            # Appended after the comparisons below, so the record carries
            # their verdicts and the baselines they used.
            pending_record = metrics
        else:
            print(
                "  --no-metrics: ran in {0:.2f}s, {1:.1f} MB peak; nothing "
                "appended to the committed history.".format(
                    metrics.get("execution_time", 0.0),
                    metrics.get("memory_usage_mb", 0.0),
                )
            )

        if not run_result.get("succeeded", False):
            print(
                "  vignette exited {0}; comparisons will still run so the "
                "report shows what was produced.".format(run_result.get("returncode"))
            )

    # -- blessing --------------------------------------------------------
    # --generate-metrics has no run of its own: the saved verdict is the one
    # to check, or a partial copy back would be blessed (CodeRabbit on #267).
    verdict = run_result if run_result is not None else read_run_result(testing_dir)
    if args.bless:
        refused = not_blessable(verdict)
        if not refused and run_result is None:
            refused = newer_than_result(test_dir)
        if refused:
            # Output that did not all come back, or a run the suite cannot
            # vouch for, would replace baselines with a partial or unknown set.
            print("  not blessed: {0}".format(refused))
        elif bless_test(test_dir, args):
            BLESSED.append(dir_name)

    # Clear verdicts an earlier run left: the numeric, CSV and text files
    # below are written only when this run has something to compare, so a
    # stale one would otherwise be read (and attributed to this run's
    # baselines) as if this run had produced it.
    forget_comparisons(testing_dir, keep_images=True)

    # -- image comparison -------------------------------------------------
    baseline_dir = baseline_root(test_dir)
    tolerance = declared_image_tolerance(test_dir)
    if tolerance is None:
        tolerance = args.image_tolerance
    elif tolerance != args.image_tolerance:
        print(
            "  {0} declares an image tolerance of {1:.4%} (suite default "
            "{2:.4%}).".format(dir_name, tolerance, args.image_tolerance)
        )
    machine_name = resolve_baseline_machine(args)
    machine_dir = machine_baseline_dir(test_dir, machine_name)
    if is_insitu(args.test_type):
        # The validator has already judged every variant's final image against
        # Testing/Baseline/ (this machine's first, --baseline-machine), and
        # run_tests.py fails the run when a variant had no baseline; the
        # images live per rank count under output/np<R>/, not in output/.
        comparison_results = []
    elif os.path.isdir(machine_dir) or getattr(args, "machine_baselines", False):
        print("  image baselines: {0} first, shared for the rest".format(machine_dir))
        comparison_results = compare_images_per_machine(
            baseline_dir, machine_dir, machine_name, test_dir, tolerance
        )
    else:
        comparison_results = compare_images(baseline_dir, test_dir, tolerance=tolerance)
    with open(os.path.join(testing_dir, IMAGE_RESULTS_FILENAME), "w") as handle:
        json.dump(comparison_results, handle, indent=4)
    with open(os.path.join(testing_dir, BASELINE_SOURCE_FILENAME), "w") as handle:
        json.dump({"baseline_ref": BASELINE_REF_NAME}, handle, indent=4)

    # -- numeric comparison ------------------------------------------------
    # An in situ vignette's validator writes its results JSON and extracts per
    # rank count under output/np<R>/ and has judged them already; reading
    # Testing/ here would take the suite's own *_comparison_results.json
    # lists for the vignette's results.
    insitu = is_insitu(args.test_type)
    numeric = None if insitu else compare_numeric_results(test_dir, args)
    if numeric is not None:
        with open(os.path.join(testing_dir, NUMERIC_RESULTS_FILENAME), "w") as handle:
            json.dump(numeric, handle, indent=4)

    # -- declared CSV extracts ---------------------------------------------
    csv_results = None if insitu else compare_csv_extracts(test_dir, args)
    if csv_results:
        with open(os.path.join(testing_dir, CSV_RESULTS_FILENAME), "w") as handle:
            json.dump(csv_results, handle, indent=4)

    # -- legacy text comparison -------------------------------------------
    text_comparison_result = None
    output_log_path = os.path.join(testing_dir, "output.log")
    if os.path.exists(output_log_path):
        known_good_value_file = os.path.join(baseline_dir, "known_good_value.txt")
        if os.path.exists(known_good_value_file):
            text_comparison_result = compare_text_files(
                output_log_path, known_good_value_file
            )
            with open(os.path.join(testing_dir, TEXT_RESULTS_FILENAME), "w") as handle:
                json.dump([{"logs_match": text_comparison_result}], handle, indent=4)
        elif not insitu:
            # ex00 through ex06 carry one; ex07 onward deliberately do not.
            # The text gate is a subset match with paths and timestamps
            # stripped, so on a vignette that already declares numeric
            # metrics and assertions it can only agree. Saying "not found"
            # made that design decision read like a missing file.
            print(
                "No legacy text baseline for {0} (by design from ex07 on; "
                "the numeric, image and CSV gates still apply)".format(dir_name)
            )
    else:
        print("Cannot find output.log file @ path: {0}".format(output_log_path))

    if pending_record is not None:
        record = dict(pending_record)
        record["verdicts"] = comparison_verdicts(
            run_result,
            comparison_results,
            numeric,
            csv_results,
            text_comparison_result,
            gpu_exempt=gpu_exemption_applies(
                testing_dir, getattr(args, "non_gpu_machine", False)
            ),
        )
        record["build"] = build_identity(run_result, args)
        record["baseline"] = baseline_identity(test_dir, comparison_results)
        record["repo"] = repo_before
        if getattr(args, "repeat", 1) > 1:
            record["repeat"] = {"index": args.repeat_index, "of": args.repeat}
        log_performance(
            dir_name,
            record,
            test_dir,
            args.machine_name,
            paraview_version=args.paraview_version,
            visit_version=args.visit_version,
            run_id=getattr(args, "run_id", None),
        )

    print("Generating metrics and graphs for {0}.".format(dir_name))
    generate_individual_graphs(test_dir, dir_name)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser():
    parser = argparse.ArgumentParser(
        description="Run or submit the Visualization Vignettes test suite.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("root_directory", type=str, help="Root dir of repo.")
    parser.add_argument(
        "--test_type", required=True, type=str, help="ParaView, VisIt or insitu"
    )
    parser.add_argument(
        "--submit",
        action="store_true",
        help="Submit tests to cluster instead of running locally. A vignette "
        "whose earlier job is still in the queue is not submitted again; "
        "collect the results with --generate-metrics once the jobs have ended.",
    )
    parser.add_argument(
        "--generate-metrics",
        action="store_true",
        help="Generate metrics and graphs without running tests. Judges the "
        "output already there, also that of --submit; a vignette whose job has "
        "not ended is not compared, and fails until it is collected.",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Clean up generated test files. A vignette whose submitted job is "
        "still at work is left as it is, and the exit code is then 13.",
    )
    parser.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Start even when Testing/prepare_machine.py --check reports the "
        "generated fixtures as missing or stale. An escape hatch, not a "
        "default: every way a stale fixture fails looks like a regression.",
    )
    parser.add_argument(
        "--test_number",
        type=int,
        nargs="+",
        help="Specify one or more test numbers to run (e.g. 0 for ex00; for "
        "the in situ suite the gs number, 1 for gs01).",
    )
    parser.add_argument(
        "--machine_name",
        type=str,
        help="Machine name used in performance metric filenames. Keep this "
        "stable across runs or the history never accumulates and the "
        "performance gate can never fire.",
    )
    parser.add_argument(
        "--paraview_version", type=str, default=None, help="ParaView version."
    )
    parser.add_argument(
        "--visit_version", type=str, default=None, help="VisIt version."
    )
    parser.add_argument(
        "--non_gpu_machine",
        action="store_true",
        default=False,
        help="Tests are running on a non-GPU machine.",
    )

    parser.add_argument(
        "--merge-summary",
        action="store_true",
        help="Merge this call's results into the summary report an earlier "
        "call of the same run wrote (e.g. the separate ex11 call), instead "
        "of replacing it. It merges only into a report written by the same run, "
        "the one whose $VV_SUMMARY_RUN matches; without one the call stops "
        "before it runs a vignette, with exit code 2. The exit code covers "
        "this call's own vignettes only: check the earlier call's too. Calls "
        "of one run must follow each other: of two that overlap, one can lose "
        "the other's results.",
    )

    parser.add_argument(
        "--stage-dir",
        default=None,
        help="Node-local directory outside the repository, such as /tmp; not one "
        "that others can write to, unless it is sticky as /tmp is. Each "
        "vignette runs from a copy of its directory there, so everything it "
        "writes (output/, logs, movies) is on node-local storage "
        "while it is timed; what it wrote to that directory is copied back "
        "afterwards. Files a tool leaves in the working directory (VisIt's "
        "visitlog.py) are not kept. Its data "
        "reads still go to the checkout. One node only; not on Windows. Off by "
        "default.",
    )

    history_group = parser.add_argument_group("performance history")
    history_group.add_argument(
        "--no-metrics",
        "--ephemeral",
        dest="write_metrics",
        action="store_false",
        default=True,
        help="Run and compare exactly as usual, but append nothing to the "
        "committed performance_metrics_<machine>.json history. Use it for "
        "experimental, debugging, or throwaway runs. The performance "
        "regression gate is skipped too, because this run contributes no "
        "record for it to compare against. Prune records that are already "
        "committed with Testing/manage_metrics.py.",
    )
    history_group.add_argument(
        "--run-id",
        dest="run_id",
        default=None,
        help="Tag every record this invocation writes with this identifier. "
        "Defaults to a generated timestamp-plus-suffix id. Pass one "
        "explicitly to group several invocations -- ParaView and VisIt, say "
        "-- into a single logical run for manage_metrics.py --remove-run.",
    )
    history_group.add_argument(
        "--repeat",
        type=int,
        default=1,
        metavar="N",
        help="Run the selected vignettes N times, in N passes over the whole "
        "selection, and record every run. One run is easily skewed by "
        "whatever else the host was doing; with three or more the dashboard "
        "can compare medians and test whether a difference is real. Every "
        "pass runs every gate, and the run fails if any pass does. The "
        "performance gate and drift judge the median of the N runs. "
        "(default: 1)",
    )

    bless_group = parser.add_argument_group("baselines")
    bless_group.add_argument(
        "--bless",
        action="store_true",
        help="Record the current output as the baseline. Without this a "
        "missing baseline is a FAILURE -- baselines are never created "
        "automatically during a normal run.",
    )
    bless_group.add_argument(
        "--baseline-ref",
        default=None,
        metavar="REF",
        help="Judge against the baselines as they were at git ref REF (a tag "
        "such as baselines/visit-3.4.2-paraview-6.1.0) instead of the working "
        "tree's, to retest an older build against the images it was blessed "
        "with. Images, numbers, CSVs and known-good text all come from REF; "
        "the vignettes themselves run as they are now. Not with --bless.",
    )
    bless_group.add_argument(
        "--machine-baselines",
        action="store_true",
        help="Judge images against Testing/Baseline/<machine_name>/ (falling back "
        "to the shared baseline per image) and, with --bless, record images "
        "there instead of in the shared directory. Once that directory exists "
        "it is used automatically. For the gates that differ by renderer "
        "(Surface LIC noise, Mesa vs GPU shading); numeric, CSV and text "
        "baselines stay shared.",
    )
    bless_group.add_argument(
        "--baseline-machine",
        default=None,
        metavar="NAME",
        help="Use Testing/Baseline/NAME/ for per-machine image baselines instead "
        "of Testing/Baseline/<machine_name>/, for a configuration that renders "
        "exactly what NAME renders (ibex-gpu VisIt uses ibex-cpu's). The run is "
        "still recorded under --machine_name.",
    )
    bless_group.add_argument(
        "--bless-shared",
        action="store_true",
        help="Allow --bless to replace the shared baselines from a machine other "
        "than the one that blessed them (the reference workstation). Normally "
        "every other machine records its own images with --machine-baselines.",
    )
    bless_group.add_argument(
        "--max-baseline-images",
        type=int,
        default=5,
        help="Maximum images to record per vignette when blessing.",
    )
    bless_group.add_argument(
        "--image-tolerance",
        type=float,
        default=verify.DEFAULT_IMAGE_TOLERANCE,
        help="Fraction of total pixels allowed to differ before an image "
        "comparison fails.",
    )
    bless_group.add_argument(
        "--rtol",
        type=float,
        default=verify.DEFAULT_RTOL,
        help="Relative tolerance for numeric metric comparison.",
    )
    bless_group.add_argument(
        "--atol",
        type=float,
        default=verify.DEFAULT_ATOL,
        help="Absolute tolerance for numeric metric comparison.",
    )

    exec_group = parser.add_argument_group("execution")
    exec_group.add_argument("--ranks", type=int, default=1, help="MPI ranks per test.")
    exec_group.add_argument("--nodes", type=int, default=1, help="Nodes per test.")
    exec_group.add_argument(
        "--threads", type=int, default=None, help="Threads per rank."
    )
    exec_group.add_argument(
        "--launcher",
        choices=("auto", "mpirun", "srun", "mpiexec", "none"),
        default="auto",
        help="How to launch pvbatch.",
    )
    exec_group.add_argument(
        "--machine",
        choices=("local", "ibex", "shaheen"),
        default="local",
        help="Execution site, forwarded to each vignette.",
    )
    exec_group.add_argument("--partition", default="batch", help="Scheduler partition.")
    exec_group.add_argument("--account", default=None, help="Scheduler account.")
    exec_group.add_argument(
        "--walltime", default="00:20:00", help="Walltime for a VisIt compute engine."
    )
    exec_group.add_argument(
        "--timeout", type=int, default=3600, help="Per-vignette timeout in seconds."
    )
    exec_group.add_argument(
        "--offscreen",
        dest="offscreen",
        action="store_true",
        default=True,
        help="Force offscreen rendering for pvbatch.",
    )
    exec_group.add_argument(
        "--no-offscreen",
        dest="offscreen",
        action="store_false",
        help="Do not force offscreen rendering (needed by the Xvfb vignettes).",
    )
    exec_group.add_argument(
        "--data-dir", default=None, help="Static dataset directory."
    )
    exec_group.add_argument(
        "--image-width", type=int, default=None, help="Image width."
    )
    exec_group.add_argument(
        "--image-height", type=int, default=None, help="Image height."
    )
    exec_group.add_argument(
        "--timesteps", type=int, default=None, help="Timesteps to process."
    )
    exec_group.add_argument(
        "--verbose", action="store_true", help="Verbose vignette logging."
    )
    exec_group.add_argument(
        "--vignette-arg",
        action="append",
        default=[],
        metavar="ARG",
        help="Extra argument forwarded verbatim to each vignette. Repeatable.",
    )
    return parser


def preflight(args, example_dirs=None):
    """Refuse to start when this machine's generated fixtures are stale.

    WHY THIS IS A GATE AND NOT A README LINE

    Three of the suite's inputs are generated per machine and none of them
    announces a mismatch. An AMR hierarchy written by ParaView 6.1.0 opens
    under 6.0.1 and quietly reads 216 points where 842 were written. A VisIt
    .session from the wrong version restores with plots missing. The XML time
    series goes stale when its source series changes. Every one of those
    surfaces as a numeric-gate failure somewhere in the middle of a suite run,
    looking exactly like a regression in the vignette.

    prepare_machine.py already knows how to check all of it in about two
    seconds. Running that check first turns "the fixtures were from the wrong
    ParaView" from a confusing failure two hours into a queue into a refusal
    to start.

    --skip-preflight exists for the case where the probe cannot find the tool
    but the run is fine anyway; it is an escape hatch, not a default.
    """
    if is_insitu(args.test_type):
        # The gray-scott vignettes read no generated fixtures. That each run's
        # build is of this checkout, its verdict checks (gs_vignette).
        print("Preflight: not needed for the in situ suite.")
        return True
    try:
        import prepare_machine
    except ImportError as exc:  # pragma: no cover - only if the file is gone
        print("Preflight skipped: {0}".format(exc))
        return True

    print("Preflight: checking this machine's generated fixtures...")
    try:
        check = ["--check", "--tool", args.test_type]
        if args.test_number:
            # Only the fixtures the selected vignettes read are required.
            # --test_number indexes the vignettes found, which is not their
            # exNN number when one is missing, and prepare_machine reasons
            # in exNN, so pass the numbers of the vignettes actually chosen.
            if example_dirs is not None:
                numbers = [
                    extract_example_number(example_dirs[i])
                    for i in args.test_number
                    if 0 <= i < len(example_dirs)
                ]
            else:
                numbers = list(args.test_number)
            check += ["--tests"] + [str(n) for n in numbers]
        if getattr(args, "data_dir", None):
            # The vignettes read their datasets from there, so check there.
            check += ["--data-dir", args.data_dir]
        status = prepare_machine.main(check)
    except SystemExit as exc:  # argparse inside prepare_machine
        status = int(exc.code or 0)
    except Exception as exc:  # noqa: BLE001 - a broken probe must not block
        print("Preflight could not run ({0}); continuing.".format(exc))
        return True

    if status == 0:
        return True

    if status == 3:
        # Only ex06's 4.3 GB download is absent. Every generated fixture is
        # current, so the other twelve vignettes are fine and there is no
        # correctness trap to walk into. Say it once and carry on.
        print(
            "Preflight: ex06's datasets are not on this machine. Everything "
            "else is current; ex06 will fail if it is selected."
        )
        return True

    print("")
    print("Refusing to start: this machine's generated fixtures are missing or")
    print("stale, and every way they fail looks like a regression in a")
    print("vignette rather than a setup problem. Fix it with:")
    print("")
    print("    python3 Testing/prepare_machine.py")
    print("")
    print("Re-run with --skip-preflight to start anyway.")
    return False


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.test_number and any(n < 0 for n in args.test_number):
        # A negative number would index the vignette list from the end
        # (-1 is ex12) while the preflight checked a different selection.
        parser.error("--test_number takes vignette numbers 0 and up")
    if args.submit and args.bless:
        parser.error(
            "--submit cannot be combined with --bless: run the suite with --bless inside the job"
        )
    if args.submit and args.generate_metrics:
        parser.error(
            "--submit cannot be combined with --generate-metrics: collect the jobs "
            "in a second call, once they have ended"
        )
    if args.stage_dir:
        if is_insitu(args.test_type):
            # Its vignettes use files beside their own directory (common/, the
            # gray-scott build), and output/ is locked where it is.
            parser.error("--stage-dir is not supported for the in situ suite")
        if os.name == "nt":
            # The stage links the checkout's data and Testing/ beside the
            # copy, and Windows makes links only with a privilege.
            parser.error("--stage-dir is not supported on Windows")
        if args.nodes > 1:
            # Ranks on the other nodes cannot see this node's storage.
            parser.error("--stage-dir needs --nodes 1: the stage is node-local")
        overridden = stage_args_overridden(args.vignette_arg)
        if overridden:
            parser.error(
                "--stage-dir: --vignette-arg must not set {0}; give the suite's "
                "own option, where it has one".format(", ".join(overridden))
            )
        elsewhere = stage_may_leave_this_node(args)
        if elsewhere:
            # srun, or VisIt's engine launcher, would start the vignette on
            # a node that cannot see this node's stage (pre-review of #267).
            parser.error("--stage-dir: {0}; the stage is node-local".format(elsewhere))
        try:
            args.stage_dir = check_stage_dir(args.stage_dir, args.root_directory)
        except ValueError as exc:
            parser.error(str(exc))
    # scancel and the time limit send SIGTERM: every run, staged or not,
    # stops its vignette's group and records that it was stopped (pre-review
    # of #267).
    install_stop_handlers()

    test_directory = os.path.join(
        args.root_directory, suite_directory_name(args.test_type)
    )
    if not os.path.isdir(test_directory):
        print("Error: {0} does not exist.".format(test_directory))
        return 2

    example_dirs = discover_vignettes(test_directory, args.test_type)

    if args.clean:
        return 13 if clean_tests(test_directory, example_dirs, args) else 0

    if args.merge_summary:
        # Before anything runs: a call refused at its end had recorded its
        # vignettes, and repeating it recorded them twice (review of #268).
        _, why_not = report_to_merge_into(
            shared_report_path(args.test_type, args.machine_name), summary_run_token()
        )
        if why_not is not None:
            print("Error: --merge-summary: {0}. Nothing was run.".format(why_not))
            return 2

    if not args.skip_preflight and not args.clean and not args.generate_metrics:
        if not preflight(args, example_dirs):
            return 2

    if args.baseline_ref:
        if args.bless:
            print("Error: --baseline-ref reads old baselines; --bless writes new ones.")
            return 2
        # The vignette reads the selected baselines too, through a temporary
        # directory this process owns. A submitted job runs after this
        # process has gone, and --generate-metrics reuses verdicts (an image
        # tolerance set from the rank count) decided against other baselines.
        if args.submit or args.generate_metrics:
            print(
                "Error: --baseline-ref needs the vignettes run here and now; "
                "it cannot be combined with --submit or --generate-metrics."
            )
            return 2
        use_baseline_ref(args.baseline_ref)

    if args.bless:
        print(
            "\n*** --bless: recording baselines from this run. Review the "
            "output images before committing them. ***\n"
        )

    if (
        is_insitu(args.test_type)
        and args.image_tolerance != verify.DEFAULT_IMAGE_TOLERANCE
    ):
        print(
            "Note: --image-tolerance does not reach the in situ validator, which "
            "judges its images with its own tolerance."
        )
    if is_insitu(args.test_type) and (args.bless or args.submit):
        # Neither is built yet for the in situ suite: --bless would copy
        # nothing (its images are under output/np<R>/), and --submit would
        # look for an sbat name these vignettes do not use.
        print(
            "Error: the in situ suite has no --{0} yet. Run it here, check the "
            "final images under output/np<R>/, and copy them to "
            "Testing/Baseline/ by hand.".format("bless" if args.bless else "submit")
        )
        return 2

    if args.repeat < 1:
        print("Error: --repeat takes 1 or more.")
        return 2
    if args.repeat > 1 and (args.bless or args.submit or args.generate_metrics):
        print(
            "Error: --repeat runs the vignettes here N times; it cannot be "
            "combined with --bless, --submit or --generate-metrics."
        )
        return 2

    if args.write_metrics:
        if not args.run_id:
            args.run_id = new_run_id()
        print("Performance history run_id: {0}".format(args.run_id))
    else:
        args.run_id = None
        print(
            "\n*** --no-metrics: this run appends nothing to the committed "
            "performance history. ***\n"
        )

    start_run_report(
        shared_report_path(args.test_type, args.machine_name),
        summary_run_token(),
        args.merge_summary,
    )

    test_failed = False
    global LOCAL_RUN
    LOCAL_RUN = not args.submit and not args.generate_metrics
    selected = example_dirs

    if args.test_number is not None and is_insitu(args.test_type):
        # The gs numbers start at 01 and have gaps (gs01, gs02, gs05), so an
        # index would run the wrong vignette: --test_number 1 ran gs02
        # (14 Dec 2026). The in situ suite selects by gs number.
        by_number = {extract_example_number(d): d for d in example_dirs}
        selected = []
        for test_number in args.test_number:
            if test_number in by_number:
                selected.append(by_number[test_number])
            else:
                print(
                    "Error: no gs{0:02d} vignette. Available: {1}".format(
                        test_number, ", ".join(example_dirs)
                    )
                )
                test_failed = True
    elif args.test_number is not None:
        selected = []
        for test_number in args.test_number:
            if test_number < len(example_dirs):
                selected.append(example_dirs[test_number])
            else:
                print(
                    "Error: Test number {0} is out of range. Available tests: "
                    "0-{1}".format(test_number, len(example_dirs) - 1)
                )
                test_failed = True

    # Once each: a second job would be refused, a second verdict could differ.
    if args.submit or args.generate_metrics:
        selected = list(dict.fromkeys(selected))

    # Whole passes rather than each vignette N times in a row: a burst of
    # load from another job then lands on one run of several vignettes, not
    # on every run of one.
    failed_snapshots = {}
    for repeat in range(1, args.repeat + 1):
        args.repeat_index = repeat
        if args.repeat > 1:
            print("\n===== pass {0} of {1} =====".format(repeat, args.repeat))
        for dir_name in selected:
            test_dir = os.path.join(test_directory, dir_name)
            run_test(test_dir, dir_name, args)
            if args.submit:
                continue
            testing_dir = os.path.join(test_dir, "Testing")
            if check_failure(testing_dir, args.non_gpu_machine):
                test_failed = True
                key = os.path.realpath(testing_dir)
                if args.repeat > 1 and key not in FAILED_PASSES:
                    # A later pass rewrites these files; keep the failure so
                    # the summary cannot say "passed" for a failed run.
                    FAILED_PASSES[key] = (repeat, args.repeat)
                    failed_snapshots[key] = snapshot_gate_files(testing_dir)

    for key, snapshot in failed_snapshots.items():
        restore_gate_files(key, snapshot)
        print(
            "{0}: the summary reports pass {1} of {2}, the first that "
            "failed.".format(key, *FAILED_PASSES[key])
        )

    create_summary_report(
        test_directory,
        args.test_type,
        args.machine_name,
        args.non_gpu_machine,
        check_performance=args.write_metrics,
        merge=args.merge_summary,
    )

    if args.submit:
        if NOT_SUBMITTED:
            print(
                "\nNot submitted, or not surely (see above): {0}".format(
                    ", ".join(NOT_SUBMITTED)
                )
            )
        if set(selected) - set(NOT_SUBMITTED):
            print("\nJobs submitted. Collect results with --generate-metrics.")
        return 13 if NOT_SUBMITTED or test_failed else 0

    if args.bless:
        not_blessed = [name for name in selected if name not in BLESSED]
        if not_blessed:
            print(
                "\nNot blessed (see above), their baselines are unchanged: "
                "{0}".format(", ".join(not_blessed))
            )
        if BLESSED:
            print("\nBaselines recorded. Re-run without --bless to verify them.")

    if test_failed:
        print("\n\n**********")
        print(
            "***** Unexpected test failure detected: consider the test_suite "
            "as NOT passed. ***** "
        )
        print("**********")
        return 13

    return 0


if __name__ == "__main__":
    sys.exit(main())
