#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# gs_vignette.py -- what every gsNN vignette shares
#
# The gsNN vignettes run the built Gray-Scott miniapp
# (Miniapps/gray-scott) with an in situ backend switched on, then judge what
# it produced. They never link the miniapp: they run its executable, the way
# a user would run their own simulation. This module holds the two halves
# every one of them needs:
#
#   * launch: write the run's settings file from the vignette's template,
#     copy the actions file where the backend looks for it, and start the
#     simulation under mpiexec or srun (main(), called by run_local.sh and
#     the .sbat scripts);
#   * judge: read the miniapp's own performance log (metadata.json,
#     summary.json, steps/node_*.jsonl; Miniapps/gray-scott/README.md,
#     Performance) into per-step numbers, check images, and write the same
#     results JSON as every other vignette through
#     Testing/vignette_common.VignetteContext, so the harness reads a gs
#     vignette the way it reads a ParaView one.
#
# Standard library only for launching. Judging images needs Pillow (as the
# harness does). No import of paraview, visit, ascent or conduit.
#
# Author: James Kress, <james@jameskress.com>

import argparse
import glob
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
TESTING_DIR = os.path.join(REPO_ROOT, "Testing")

# ascent and catalyst draw in situ; pvti writes ParaView image files for a
# post hoc step (gs02); export is Catalyst with a script ParaView exports
# from the vignette's saved state just before the run (gs03).
VARIANTS = ("ascent", "catalyst", "pvti", "export")
# The backend each variant runs, which picks its binary (GS_BIN_<BACKEND>)
# and its settings template (<prefix>_<backend>.json).
VARIANT_BACKEND = {"export": "catalyst"}

# Where each backend looks for its actions. Ascent reads ascent_actions.yaml
# from the working directory unless told otherwise; Catalyst is given the
# script's path in the settings file.
ASCENT_ACTIONS_NAME = "ascent_actions.yaml"
# Written into every run directory the launcher makes, so a later launch
# knows the directory is its own to replace.
RUN_MARKER = ".gs_vignette_run"
# The simulation's exit status, written by the launcher when it ends.
LAUNCH_RECORD = "launch.json"
# The export step's status, time and script (the export variant).
EXPORT_RECORD = "export_launch.json"


def backend(variant):
    """The backend a variant runs: itself, unless VARIANT_BACKEND says."""
    return VARIANT_BACKEND.get(variant, variant)


def run_owner(work):
    """The launcher process that made a run directory, if it is still
    running on this host; None otherwise. Two launches into the same
    directory at once would otherwise let the second delete the first's
    evidence mid-run."""
    try:
        with open(os.path.join(work, RUN_MARKER)) as handle:
            marker = json.load(handle)
    except (OSError, ValueError):
        return None
    pid = marker.get("pid")
    if marker.get("host") != socket.gethostname() or not pid or pid == os.getpid():
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return pid
    # A PID is reused once its process ends. Where /proc shows what a
    # process is running, only a gs_vignette.py launch counts as the owner.
    try:
        with open("/proc/{0}/cmdline".format(pid), "rb") as handle:
            if b"gs_vignette" not in handle.read():
                return None
    except OSError:
        pass
    return pid


# ---------------------------------------------------------------------------
# Finding the build
# ---------------------------------------------------------------------------
def gs_binary(explicit=None, variant=None):
    """The gray-scott executable for one variant: --gs-bin, then
    $GS_BIN_ASCENT / $GS_BIN_CATALYST / $GS_BIN_PVTI for the variant's
    backend (the export variant runs Catalyst), then $GS_BIN.

    One binary usually has every backend. The per-variant variables are for
    a site where two backends cannot share a process: on Shaheen the site
    ParaView builds Viskores with 64-bit ids and Ascent brings its own with
    32-bit ids, so Catalyst and Ascent are two builds there.

    There is deliberately no search of build directories. Two builds against
    different ParaView or Ascent versions give different pictures, and a
    vignette that quietly picked the newest one would bless whichever was
    lying around.
    """
    names = ["GS_BIN"]
    if variant:
        names.insert(0, "GS_BIN_" + backend(variant).upper())
    source, path = "--gs-bin", explicit
    for name in names:
        if path:
            break
        source, path = name, os.environ.get(name, "")
    if not path:
        raise SystemExit(
            "error: no gray-scott executable. Set {0} (or pass --gs-bin) to "
            "the miniapp you built: Miniapps/gray-scott/build/<preset>/gray-scott. "
            "Miniapps/gray-scott/README.md has the build steps.".format(
                " or ".join(names)
            )
        )
    path = os.path.abspath(os.path.expanduser(path))
    if not os.access(path, os.X_OK):
        raise SystemExit(
            "error: {0}={1} is not an executable file".format(source, path)
        )
    return path


def _cmake_cache_value(build_dir, key):
    """One value from the CMakeCache.txt beside the binary, or None."""
    cache = os.path.join(build_dir, "CMakeCache.txt")
    try:
        with open(cache) as handle:
            for line in handle:
                name, _, value = line.partition("=")
                if name.split(":")[0] == key:
                    return value.strip()
    except OSError:
        return None
    return None


def catalyst_library_dir(gs_bin, explicit=None):
    """The Catalyst implementation directory (the one holding
    libcatalyst-paraview.so): --catalyst-lib, then $CATALYST_LIB, then
    $GS_CATALYST_LIB_PATH (which a site install's MODULES.sh exports), then
    the ParaView the binary was built against.

    The last is the right default, not a convenience: Catalyst must load the
    ParaView whose VTK the miniapp linked, or two VTKs end up in one process
    (Miniapps/gray-scott/README.md). The build's catalyst_DIR is
    <install>/lib/cmake/catalyst-2.0, so the implementation is
    <install>/lib/catalyst.
    """
    path = (
        explicit
        or os.environ.get("CATALYST_LIB", "")
        or os.environ.get("GS_CATALYST_LIB_PATH", "")
    )
    if not path:
        cmake_dir = _cmake_cache_value(os.path.dirname(gs_bin), "catalyst_DIR")
        if cmake_dir:
            path = os.path.normpath(os.path.join(cmake_dir, "..", "..", "catalyst"))
    if not path or not os.path.isdir(path):
        raise SystemExit(
            "error: cannot find the Catalyst implementation directory (the one "
            "with libcatalyst-paraview.so). Set CATALYST_LIB, or build "
            "gray-scott with ENABLE_CATALYST=ON so its CMakeCache.txt names it."
        )
    return os.path.abspath(path)


def paraview_tool(gs_bin, tool="pvbatch", explicit=None, catalyst_lib=None):
    """A ParaView executable (pvbatch) from the ParaView the binary was built
    against: --pvbatch, else $GS_PVBATCH, else <install>/bin/<tool> found
    from the build's VTK_DIR (<install>/lib/cmake/paraview-X.Y/vtk), else
    from the Catalyst implementation directory (<install>/lib/catalyst; the
    one --catalyst-lib named, if any), for an install without its build tree.

    The post hoc picture must come from the same ParaView as the in situ
    one, or a difference between the two pictures could be a version
    difference rather than anything about in situ.
    """
    path = explicit or os.environ.get("GS_PVBATCH", "")
    if not path:
        vtk_dir = _cmake_cache_value(os.path.dirname(gs_bin), "VTK_DIR")
        if vtk_dir:
            path = os.path.normpath(
                os.path.join(vtk_dir, "..", "..", "..", "..", "bin", tool)
            )
    if not path:
        try:
            catalyst = catalyst_library_dir(gs_bin, catalyst_lib)
        except SystemExit:
            catalyst = None
        if catalyst:
            path = os.path.normpath(os.path.join(catalyst, "..", "..", "bin", tool))
    if not path or not os.access(path, os.X_OK):
        raise SystemExit(
            "error: cannot find {0} from the ParaView gray-scott was built "
            "against. Set GS_PVBATCH.".format(tool)
        )
    return os.path.abspath(path)


# ---------------------------------------------------------------------------
# Launching
# ---------------------------------------------------------------------------
def write_settings(template, destination, overrides):
    """Copy a settings template with some keys replaced.

    The miniapp reads every key it knows and stops on a missing one, so the
    templates carry the full set and only run-specific keys are replaced.
    """
    with open(template) as handle:
        settings = json.load(handle)
    unknown = sorted(set(overrides) - set(settings))
    if unknown:
        raise SystemExit(
            "error: {0} has no key(s) {1}; templates carry every key".format(
                template, ", ".join(unknown)
            )
        )
    settings.update(overrides)
    with open(destination, "w") as handle:
        json.dump(settings, handle, indent=4)
        handle.write("\n")
    return settings


def launcher_command(launcher, ranks):
    """The MPI launcher as a list: "mpiexec" -> mpiexec -n R; "srun" ->
    srun -n R; anything else is used as given with {ranks} filled in."""
    if launcher in ("mpiexec", "mpirun"):
        return [launcher, "-n", str(ranks)]
    if launcher == "srun":
        return ["srun", "-n", str(ranks)]
    return shlex.split(launcher.format(ranks=ranks))


def prepare_and_run(args):
    """Set up one run directory and run the simulation in it. Returns the
    simulation's exit status, or for the export variant the export's when it
    wrote no script (then the simulation does not run)."""
    vignette_dir = os.path.abspath(args.vignette_dir)
    name = os.path.basename(vignette_dir)
    prefix = name.split("_")[0]
    gs_bin = gs_binary(args.gs_bin, args.variant)

    work = os.path.abspath(args.work)
    if os.path.exists(work):
        # A run directory is the evidence for one verdict. Mixing an old
        # run's images with a new one's would let a run that drew nothing
        # pass on the previous run's pictures, so it is replaced. Only one
        # this launcher made, though: check what it is before the first rm
        # (AGENTS.md), so a mistyped --work cannot delete someone's data.
        if os.listdir(work) and not os.path.isfile(os.path.join(work, RUN_MARKER)):
            raise SystemExit(
                "error: {0} exists and is not a gs run directory (no {1}); "
                "refusing to delete it. Pick an empty or new --work.".format(
                    work, RUN_MARKER
                )
            )
        owner = run_owner(work)
        if owner:
            raise SystemExit(
                "error: {0} belongs to a launch that is still running (process "
                "{1}); refusing to delete its evidence. Wait for it, or give "
                "this run another directory (GS_OUTPUT).".format(work, owner)
            )
        shutil.rmtree(work)
    os.makedirs(work)
    with open(os.path.join(work, RUN_MARKER), "w") as marker:
        json.dump(
            {
                "made_by": "In_Situ_Vignettes/common/gs_vignette.py",
                "vignette": name,
                "host": socket.gethostname(),
                "pid": os.getpid(),
            },
            marker,
        )

    template = os.path.join(
        vignette_dir, "{0}_{1}.json".format(prefix, backend(args.variant))
    )
    overrides = {"perf_dir": "perf"}
    if args.variant == "ascent":
        shutil.copy(
            os.path.join(vignette_dir, "{0}_actions.yaml".format(prefix)),
            os.path.join(work, ASCENT_ACTIONS_NAME),
        )
    elif args.variant == "catalyst":
        overrides["catalyst_script_path"] = os.path.join(
            vignette_dir, "{0}_catalyst.py".format(prefix)
        )
        overrides["catalyst_lib_path"] = catalyst_library_dir(gs_bin, args.catalyst_lib)
    elif args.variant == "export":
        # The library first: found missing after the export, it would leave
        # a successful export record and a simulation that never started.
        try:
            catalyst_lib = catalyst_library_dir(gs_bin, args.catalyst_lib)
        except SystemExit as exc:
            record_export_failure(work, exc)
            raise
        script, status = export_catalyst_script(args, vignette_dir, prefix, work)
        if script is None:
            # No script, nothing to run: the verdict reads export_launch.json.
            return status or 1
        overrides["catalyst_script_path"] = script
        overrides["catalyst_lib_path"] = catalyst_lib
    for item in args.set or ():
        key, _, value = item.partition("=")
        try:
            overrides[key] = json.loads(value)
        except ValueError:
            raise SystemExit(
                "error: --set {0}: the value is JSON, so quote a string: "
                "--set '{1}=\"{2}\"'".format(item, key, value)
            )
    write_settings(template, os.path.join(work, "settings.json"), overrides)

    command = launcher_command(args.launcher, args.ranks) + [
        gs_bin,
        "--settings-file=settings.json",
    ]
    print(
        "[{0}] {1} on {2} rank(s) in {3}".format(name, args.variant, args.ranks, work)
    )
    print("[{0}] $ {1}".format(name, " ".join(shlex.quote(c) for c in command)))
    sys.stdout.flush()
    with open(os.path.join(work, "simulation.log"), "w") as log:
        status = subprocess.call(
            command, cwd=work, stdout=log, stderr=subprocess.STDOUT
        )
    print(
        "[{0}] simulation exit status {1} (log: {2})".format(
            name, status, os.path.join(work, "simulation.log")
        )
    )
    # The exit status, for a verdict run without --sim-status: a simulation
    # can fail in teardown after writing every image, and that must not pass.
    with open(os.path.join(work, LAUNCH_RECORD), "w") as handle:
        json.dump({"status": status}, handle)

    # A post hoc step, for a vignette that has one (gs02): read the files the
    # simulation wrote and draw from them, on the same ranks. Its exit status
    # and wall time, measured here so they include starting ParaView, go to
    # posthoc_launch.json for the verdict.
    posthoc = os.path.join(vignette_dir, "{0}_posthoc.py".format(prefix))
    if args.variant == "pvti" and status == 0 and os.path.isfile(posthoc):
        pvbatch = paraview_tool(gs_bin, "pvbatch", args.pvbatch, args.catalyst_lib)
        command = launcher_command(args.launcher, args.ranks) + [
            pvbatch,
            "--force-offscreen-rendering",
            posthoc,
            "--run-dir",
            work,
        ]
        print(
            "[{0}] post hoc: {1}".format(
                name, " ".join(shlex.quote(c) for c in command)
            )
        )
        sys.stdout.flush()
        start = time.time()
        with open(os.path.join(work, "posthoc.log"), "w") as log:
            post_status = subprocess.call(
                command, cwd=work, stdout=log, stderr=subprocess.STDOUT
            )
        wall = time.time() - start
        with open(os.path.join(work, "posthoc_launch.json"), "w") as handle:
            json.dump(
                {"status": post_status, "wall_s": wall, "pvbatch": pvbatch}, handle
            )
        print(
            "[{0}] post hoc exit status {1}, {2:.1f} s".format(name, post_status, wall)
        )
        if post_status != 0:
            status = post_status
    return status


def record_export_failure(work, error, state=None):
    """An export that could not start, in export_launch.json, so the verdict
    can say why there is no script."""
    with open(os.path.join(work, EXPORT_RECORD), "w") as handle:
        json.dump(
            {"status": None, "script": None, "state": state, "error": str(error)},
            handle,
        )


def export_catalyst_script(args, vignette_dir, prefix, work):
    """The export variant's first step: <prefix>_export.py in pvbatch loads
    the vignette's saved ParaView state (<prefix>_pipeline.pvsm) and writes a
    Catalyst script into the run directory, through the same function the
    GUI's File > Save Catalyst State calls. One rank, through the site
    launcher: pvbatch started bare on a compute node may not start MPI.

    Returns (script path or None, pvbatch exit status). The status, wall
    time and script go to export_launch.json for the verdict; a pvbatch that
    exits 0 without writing the script counts as no script.
    """
    name = os.path.basename(vignette_dir)
    exporter = os.path.join(vignette_dir, "{0}_export.py".format(prefix))
    state = os.path.join(vignette_dir, "{0}_pipeline.pvsm".format(prefix))
    output = os.path.join(work, "{0}_catalyst.py".format(prefix))
    record = os.path.join(work, EXPORT_RECORD)
    try:
        missing = [p for p in (exporter, state) if not os.path.isfile(p)]
        if missing:
            raise SystemExit(
                "error: the export variant needs {0}; {1} has no export "
                "step".format(" and ".join(missing), name)
            )
        pvbatch = paraview_tool(
            gs_binary(args.gs_bin, args.variant),
            "pvbatch",
            args.pvbatch,
            args.catalyst_lib,
        )
    except SystemExit as exc:
        record_export_failure(work, exc, state)
        raise
    # One rank through the site launcher. The cluster scripts' launchers pin
    # one node today; a multi-node configuration (#188) needs its own
    # one-node launcher here, or srun is asked for 1 task on several nodes.
    command = launcher_command(args.launcher, 1) + [
        pvbatch,
        "--force-offscreen-rendering",
        exporter,
        "--state",
        state,
        "--output",
        output,
    ]
    print("[{0}] export: {1}".format(name, " ".join(shlex.quote(c) for c in command)))
    sys.stdout.flush()
    start = time.time()
    try:
        with open(os.path.join(work, "export.log"), "w") as log:
            status = subprocess.call(
                command, cwd=work, stdout=log, stderr=subprocess.STDOUT
            )
    except OSError as exc:  # no such launcher, for one
        error = "error: cannot run the export ({0}): {1}".format(command[0], exc)
        record_export_failure(work, error, state)
        raise SystemExit(error)
    wall = time.time() - start
    script = output if status == 0 and os.path.isfile(output) else None
    with open(record, "w") as handle:
        json.dump(
            {
                "status": status,
                "wall_s": wall,
                "pvbatch": pvbatch,
                "state": state,
                "script": script,
            },
            handle,
        )
    print(
        "[{0}] export exit status {1}, {2:.1f} s, script {3}".format(
            name, status, wall, script or "not written"
        )
    )
    return script, status


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run one gsNN vignette's simulation in a fresh directory."
    )
    parser.add_argument("--vignette-dir", required=True)
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--ranks", type=int, default=2)
    parser.add_argument("--work", required=True, help="run directory (replaced)")
    parser.add_argument(
        "--launcher",
        default=os.environ.get("GS_LAUNCHER", "mpiexec"),
        help="mpiexec, srun, or a command with {ranks}",
    )
    parser.add_argument("--gs-bin", default=None)
    parser.add_argument("--catalyst-lib", default=None)
    parser.add_argument("--pvbatch", default=None, help="for a post hoc or export step")
    parser.add_argument(
        "--set",
        action="append",
        metavar="KEY=JSON",
        help="replace a settings key, e.g. --set L=128 (value parsed as JSON)",
    )
    return prepare_and_run(parser.parse_args(argv))


# ---------------------------------------------------------------------------
# Judging
# ---------------------------------------------------------------------------
def import_harness():
    """Testing/vignette_common.py and Testing/verify.py, imported by path."""
    if TESTING_DIR not in sys.path:
        sys.path.insert(0, TESTING_DIR)
    import vignette_common  # noqa: E402
    import verify  # noqa: E402

    return vignette_common, verify


def _variant_pairs(items, what, convert=str):
    """["ascent=DIR", ...] -> {"ascent": DIR}, refusing unknown variants."""
    pairs = {}
    for item in items or ():
        variant, sep, value = item.partition("=")
        if not sep or variant not in VARIANTS:
            raise SystemExit(
                "error: {0} {1!r}: expected VARIANT=VALUE with VARIANT one of "
                "{2}".format(what, item, ", ".join(VARIANTS))
            )
        if variant in pairs:
            raise SystemExit("error: {0} given twice for {1}".format(what, variant))
        pairs[variant] = convert(value)
    return pairs


def validator_args(name, description, argv=None, extend=None):
    """The shared vignette CLI (Testing/vignette_common.build_parser) plus
    what every gs validator needs: each variant's run directory.

    One validator call judges every variant of one rank count and writes one
    results JSON named after the vignette's directory, which is where the
    harness looks for it (Testing/<dir>_results.json). Assertions, metrics
    and images carry the variant in their names.
    """
    vignette_common, _ = import_harness()

    def add(parser):
        group = parser.add_argument_group("in situ runs")
        group.add_argument(
            "--run",
            action="append",
            required=True,
            metavar="VARIANT=DIR",
            help="a variant's run directory; repeat for each variant",
        )
        group.add_argument(
            "--sim-status",
            action="append",
            metavar="VARIANT=STATUS",
            help="a variant's simulation exit status, as the launcher saw it",
        )
        group.add_argument(
            "--reference-run",
            action="append",
            metavar="VARIANT=DIR",
            help="the same variant on another rank count; its final image "
            "must match this one's (the seam check)",
        )
        group.add_argument(
            "--baseline-machine",
            default=os.environ.get("VV_BASELINE_MACHINE", ""),
            help="judge final images against Testing/Baseline/<name>/ first "
            "(a renderer's own baselines), then the shared ones",
        )
        if extend:
            extend(group)

    args = vignette_common.parse_args(
        name, "In situ", description, extend=add, argv=argv
    )
    args.runs = _variant_pairs(args.run, "--run", os.path.abspath)
    args.sim_status = _variant_pairs(args.sim_status, "--sim-status", int)
    args.reference_runs = _variant_pairs(
        args.reference_run, "--reference-run", os.path.abspath
    )
    for what, given in (
        ("--sim-status", args.sim_status),
        ("--reference-run", args.reference_runs),
    ):
        unused = sorted(set(given) - set(args.runs))
        if unused:
            raise SystemExit(
                "error: {0} for {1}, which has no --run".format(what, ", ".join(unused))
            )
    return args


def perf_record(run_dir):
    """The run's performance log directory: the one directory under
    <run_dir>/perf that holds metadata.json. More than one means the run
    directory was reused, and its numbers cannot be told apart."""
    found = sorted(glob.glob(os.path.join(run_dir, "perf", "*", "metadata.json")))
    if len(found) != 1:
        raise RuntimeError(
            "expected one performance record under {0}/perf, found {1}".format(
                run_dir, len(found)
            )
        )
    return os.path.dirname(found[0])


def read_json(path):
    with open(path) as handle:
        return json.load(handle)


def step_maxima(perf_dir, timers=("compute_step", "write_step")):
    """{step: {"ranks": n, "backend_bytes": max, timer: max, ...}} from
    steps/node_*.jsonl (or rank_*.jsonl), reduced while reading.

    Only the per-step maxima are kept: at 8 Shaheen nodes a 1000-step run is
    about 1.5 million records, too many to hold as dictionaries.
    """
    steps = {}
    rss = 0.0
    for path in sorted(glob.glob(os.path.join(perf_dir, "steps", "*.jsonl"))):
        with open(path) as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                entry = steps.setdefault(
                    record["step"],
                    dict({t: 0.0 for t in timers}, ranks=0, backend_bytes=0.0),
                )
                entry["ranks"] += 1
                entry["backend_bytes"] = max(
                    entry["backend_bytes"], record["c"].get("backend_bytes", 0.0)
                )
                for timer in timers:
                    entry[timer] = max(entry[timer], record["t"].get(timer, 0.0))
                rss = max(rss, record.get("rss_MB", 0.0))
    return steps, rss


def step_summary(perf_dir, ranks):
    """Per-step timings, each step's time being the slowest rank's (that is
    what the step costs the job).

    sim_s_per_step   mean compute_step (halo + stencil) over every step
    vis_first_s      the first output step's whole backend call. Reported
                     apart from the rest: it includes building the backend's
                     pipeline, and for Catalyst importing ParaView's Python,
                     which is seconds, once
    vis_s_per_step   mean backend call over the other output steps; None
                     when there is only one output step (nothing to average,
                     and 0.0 would read as free rendering)
    vis_total_s      every output step's backend call, summed: the time the
                     job spent in output calls
    output_steps     steps on which the backend was called
    """
    steps, rss = step_maxima(perf_dir)
    if not steps:
        raise RuntimeError(
            "no step records in {0}/steps: was gray-scott built with "
            "ENABLE_TIMERS=ON?".format(perf_dir)
        )
    short = sorted(s for s, entry in steps.items() if entry["ranks"] != ranks)
    if short:
        raise RuntimeError(
            "steps {0} have records from fewer than {1} ranks".format(short[:5], ranks)
        )

    ordered = sorted(steps)
    output_steps = [s for s in ordered if steps[s]["backend_bytes"] > 0]
    sim = [steps[s]["compute_step"] for s in ordered]
    vis = [steps[s]["write_step"] for s in output_steps]
    return {
        "steps": len(ordered),
        "output_steps": output_steps,
        "recorded_steps": ordered,
        "sim_s_per_step": sum(sim) / len(sim),
        "vis_first_s": vis[0] if vis else None,
        "vis_s_per_step": (sum(vis[1:]) / len(vis[1:])) if len(vis) > 1 else None,
        "vis_total_s": sum(vis),
        "rss_max_MB": rss,
    }


def expected_output_steps(problem):
    """The steps the miniapp calls its backend on: every plotgap-th step
    from where the loop starts (a restart's step) once burn-in is over
    (main.cpp: it >= burn_in_steps && it % plotgap == 0)."""
    start = problem.get("restart_step", 0) or 0
    burn_in = problem.get("burn_in_steps", 0) or 0
    return [
        it
        for it in range(start, problem["steps"])
        if it >= burn_in and it % problem["plotgap"] == 0
    ]


def files_bytes(paths):
    return sum(os.path.getsize(p) for p in paths if os.path.isfile(p))


def tree_bytes(root):
    total = 0
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            total += os.path.getsize(os.path.join(dirpath, name))
    return total


def image_is_blank(path, min_colours=16):
    """True when an image has almost no distinct colours: an empty scene,
    a render window that never drew, a backend that wrote the background
    only. Pillow's getcolors returns None above maxcolors, which is the
    healthy case."""
    from PIL import Image

    with Image.open(path) as image:
        colours = image.convert("RGB").getcolors(maxcolors=min_colours)
    return colours is not None


def check_baseline(ctx, verify, vignette_dir, args, image, label, tolerance=None):
    """Judge a final image (already copied to the output directory under its
    baseline name) against the blessed baseline, when there is one.

    The harness makes the same comparison on the output directory; doing it
    here too means run_local.sh and the site scripts give a complete verdict
    on their own. A per-machine baseline (Testing/Baseline/<machine>/, for a
    renderer that draws differently, as AGENTS.md describes) wins over the
    shared one. No baseline is a note, not a failure: the harness is the
    place where a missing baseline fails. The comparison's status is not a
    metric: it differs by renderer, and metrics are gated everywhere.
    """
    name = os.path.basename(image)
    root = os.environ.get("VV_BASELINE_DIR") or os.path.join(
        vignette_dir, "Testing", "Baseline"
    )
    candidates = []
    if args.baseline_machine:
        candidates.append(os.path.join(root, args.baseline_machine, name))
    candidates.append(os.path.join(root, name))
    baseline = next((c for c in candidates if os.path.isfile(c)), None)
    if baseline is None:
        ctx.notes.append("no baseline for {0} under {1}".format(name, root))
        ctx.log("no baseline for {0}; baseline check skipped".format(name))
        return None
    if tolerance is None:
        tolerance = verify.DEFAULT_IMAGE_TOLERANCE
    result = verify.compare_single_image(baseline, image, tolerance)
    return ctx.assert_true(
        "{0}: final image matches the baseline".format(label),
        not verify.is_image_failure(result["status"]),
        "{0}: {1} {2}".format(
            os.path.relpath(baseline, vignette_dir),
            result["status"],
            result.get("detail", ""),
        ),
    )


def judge_run(ctx, args, variant):
    """The checks every gs vignette makes of one variant's simulation run.
    Returns what the vignette's own checks need: run_dir, perf, meta,
    problem, stats, summary and expected (the steps the backend should have
    been called on). Assertions and metrics are prefixed with the variant.
    Timings are not recorded here: see timing_row()."""
    run_dir = args.runs[variant]
    status = args.sim_status.get(variant)
    if status is None:
        # Run without --sim-status: the launcher's own record of the exit.
        record = os.path.join(run_dir, LAUNCH_RECORD)
        status = read_json(record).get("status") if os.path.isfile(record) else None
    ctx.assert_true(
        "{0}: simulation exited cleanly".format(variant),
        status == 0,
        "exit status {0}; see {1}/simulation.log".format(status, run_dir)
        if status is not None
        else "exit status unknown: no --sim-status and no {0} in {1}".format(
            LAUNCH_RECORD, run_dir
        ),
    )
    perf = perf_record(run_dir)
    meta = read_json(os.path.join(perf, "metadata.json"))
    record_run_facts(ctx, meta, perf, variant)
    ranks = meta["mpi"]["ranks"]
    ctx.assert_true(
        "{0}: ran on the requested rank count".format(variant),
        ranks == args.ranks,
        "metadata says {0}, asked for {1}".format(ranks, args.ranks),
    )
    stats = step_summary(perf, ranks)
    # Every simulated step has a record, so the per-step timings describe
    # the whole run: a step log cut on a record boundary still parses, and
    # the run can exit 0 (the logger reports a failed write on stderr).
    first = meta["problem"].get("restart_step", 0) or 0
    simulated = list(range(first, meta["problem"]["steps"]))
    recorded = stats["recorded_steps"]
    complete = ctx.assert_true(
        "{0}: every step has a performance record".format(variant),
        recorded == simulated,
        "{0} of {1} steps recorded{2}".format(
            len(recorded),
            len(simulated),
            "; first missing {0}".format(min(set(simulated) - set(recorded)))
            if set(simulated) - set(recorded)
            else "",
        ),
    )
    expected = expected_output_steps(meta["problem"])
    ctx.add_metric("{0}_output_steps".format(variant), len(stats["output_steps"]))
    ctx.assert_true(
        "{0}: the backend was called every plotgap steps".format(variant),
        stats["output_steps"] == expected,
        "called on {0}".format(stats["output_steps"]),
    )
    return {
        "variant": variant,
        "run_dir": run_dir,
        # False when steps are missing from the log: its averages would
        # describe part of the run, so timing_row leaves them out.
        "complete": complete,
        "perf": perf,
        "meta": meta,
        "problem": meta["problem"],
        "stats": stats,
        "summary": read_json(os.path.join(perf, "summary.json")),
        "expected": expected,
    }


STEP_IN_NAME = re.compile(r"(\d+)\.[^.]+$")


def step_in_name(path):
    """The step number a file name ends with (gs01_ascent_000900.png,
    gs-0900.pvti), or None."""
    found = STEP_IN_NAME.search(os.path.basename(path))
    return int(found.group(1)) if found else None


def judge_file_steps(ctx, label, paths, expected):
    """The files are for exactly the expected steps: a count alone passes
    a file written for step 850 in place of step 800."""
    steps = [step_in_name(p) for p in paths]
    missing = sorted(set(expected) - set(steps))
    extra = sorted(set(steps) - set(expected), key=lambda s: (s is None, s))
    ctx.assert_true(
        label,
        not missing and not extra,
        "missing steps {0}; unexpected {1}".format(missing, extra)
        if missing or extra
        else "",
    )


def judge_images(ctx, variant, run_dir, pattern, expected):
    """One non-blank image per output step in `expected` (the steps).
    Returns (images, final image)."""
    images = sorted_images(run_dir, pattern)
    ctx.add_metric("{0}_images_written".format(variant), len(images))
    # Checked apart from the count: settings with no output step expect no
    # images, and the count alone would then pass a backend that drew nothing.
    ctx.assert_true(
        "{0}: drew at least one image".format(variant),
        bool(images),
        "no {0} in {1}".format(pattern, run_dir),
    )
    ctx.assert_true(
        "{0}: one image per output step".format(variant),
        len(images) == len(expected),
        "{0} images for {1}".format(len(images), len(expected)),
    )
    judge_file_steps(
        ctx, "{0}: an image for each output step".format(variant), images, expected
    )
    blank = [os.path.basename(p) for p in images if image_is_blank(p)]
    ctx.assert_true(
        "{0}: no image is blank".format(variant),
        not blank,
        "blank: {0}".format(blank) if blank else "",
    )
    return images, final_image(images)


def sorted_images(run_dir, pattern):
    """A run's images in step order. The same order picks the final image
    of this run and of the reference run, so the two are the same step."""
    return sorted(glob.glob(os.path.join(run_dir, pattern)), key=_image_order)


def final_image(images):
    return images[-1] if images else None


def _image_order(path):
    # By step, so the final image is the last step's even past step 999999.
    step = step_in_name(path)
    return (step is None, step if step is not None else 0, path)


def judge_final_image(ctx, verify, vignette_dir, args, variant, last, pattern):
    """Copy a variant's final picture into the output directory as
    <vignette>_<variant>.png (the image the harness compares with its
    baseline), check it against the baseline, and, given a reference run,
    against the same variant's final picture on another rank count."""
    if not last:
        return None
    image = ctx.image_path("{0}_{1}.png".format(ctx.name, variant))
    shutil.copy(last, image)
    check_baseline(ctx, verify, vignette_dir, args, image, variant)
    reference_dir = args.reference_runs.get(variant)
    if reference_dir:
        check_reference_run(ctx, verify, variant, reference_dir, last, pattern)
    return image


def check_reference_run(ctx, verify, variant, reference_dir, last, pattern):
    """The seam check: this run's final picture against the same variant's
    on another rank count. It was asked for, so a reference that drew nothing
    or does not exist fails it; the message says which run to look at."""
    name = "{0}: final image matches the other rank count".format(variant)
    if not os.path.isdir(reference_dir):
        return ctx.assert_true(
            name, False, "no reference run directory {0}".format(reference_dir)
        )
    reference = final_image(sorted_images(reference_dir, pattern))
    if reference is None:
        return ctx.assert_true(
            name,
            False,
            "the reference run {0} drew no picture; its own verdict says "
            "why".format(reference_dir),
        )
    return compare_final(ctx, verify, name, reference, last)


def compare_final(ctx, verify, name, reference, image):
    """Assert two final pictures agree within the suite's image tolerance."""
    if reference is None or image is None:
        return ctx.assert_true(
            name,
            False,
            "no reference picture" if reference is None else "no picture from this run",
        )
    result = verify.compare_single_image(
        reference, image, verify.DEFAULT_IMAGE_TOLERANCE
    )
    return ctx.assert_true(
        name,
        not verify.is_image_failure(result["status"]),
        "{0} vs {1}: {2} {3}".format(
            os.path.relpath(reference, os.path.dirname(os.path.dirname(reference))),
            os.path.relpath(image, os.path.dirname(os.path.dirname(image))),
            result["status"],
            result.get("detail", ""),
        ),
    )


# Columns of <vignette>_insitu_timing.csv, agreed with the regression-suite
# session for the harness insitu kind (#184). Never gated: these change with
# machine, ranks and load, so they go to a CSV, not to metrics.
TIMING_COLUMNS = (
    "variant",
    "ranks",
    "sim_s_per_step",
    "vis_s_per_step",
    "vis_first_step_s",
    "bytes_written",
)


def timing_row(run, ranks, bytes_written):
    """One CSV row. The seconds are left empty for a run whose step log is
    incomplete (judge_run has failed it): an average over part of the run
    would read as the run's cost."""
    stats = run["stats"]
    complete = run.get("complete", True)

    def seconds(value):
        return "" if value is None or not complete else round(value, 6)

    return {
        "variant": run["variant"],
        "ranks": ranks,
        "sim_s_per_step": seconds(stats["sim_s_per_step"]),
        "vis_s_per_step": seconds(stats["vis_s_per_step"]),
        "vis_first_step_s": seconds(stats["vis_first_s"]),
        "bytes_written": int(bytes_written),
    }


def write_timings(ctx, rows):
    """<vignette>_insitu_timing.csv in the output directory, one row per
    variant, in TIMING_COLUMNS order."""
    ordered = [{key: row[key] for key in TIMING_COLUMNS} for row in rows]
    return ctx.write_timing_csv("{0}_insitu_timing.csv".format(ctx.name), ordered)


def log_cost(ctx, run):
    stats = run["stats"]
    if stats["vis_s_per_step"] is not None and run.get("complete", True):
        ctx.log(
            "{0}: simulation {1:.2f} ms/step; backend {2:.1f} ms per call after "
            "a first of {3:.2f} s".format(
                run["variant"],
                1e3 * stats["sim_s_per_step"],
                1e3 * stats["vis_s_per_step"],
                stats["vis_first_s"],
            )
        )


def record_run_facts(ctx, meta, perf, variant):
    """Notes that say what ran, so a record can be traced to a build.
    Environment facts belong in notes, not metrics (AGENTS.md)."""
    backend_meta = meta.get("backend", {})
    git = meta.get("git", {})
    mpi = meta.get("mpi", {})
    note = ctx.notes.append
    note("{0}: backend: {1}".format(variant, backend_meta.get("version")))
    note(
        "{0}: gray-scott: {1} ({2})".format(
            variant, git.get("commit"), git.get("describe")
        )
    )
    note("{0}: decomposition: {1}".format(variant, mpi.get("decomposition")))
    note("{0}: performance log: {1}".format(variant, perf))
    if backend_meta.get("implementation_library"):
        note(
            "{0}: catalyst library: {1}".format(
                variant, backend_meta["implementation_library"]
            )
        )


if __name__ == "__main__":
    sys.exit(main())
