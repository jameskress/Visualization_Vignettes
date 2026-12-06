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
import shlex
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
TESTING_DIR = os.path.join(REPO_ROOT, "Testing")

VARIANTS = ("ascent", "catalyst")

# Where each backend looks for its actions. Ascent reads ascent_actions.yaml
# from the working directory unless told otherwise; Catalyst is given the
# script's path in the settings file.
ASCENT_ACTIONS_NAME = "ascent_actions.yaml"
# Written into every run directory the launcher makes, so a later launch
# knows the directory is its own to replace.
RUN_MARKER = ".gs_vignette_run"


# ---------------------------------------------------------------------------
# Finding the build
# ---------------------------------------------------------------------------
def gs_binary(explicit=None):
    """The gray-scott executable: --gs-bin, then $GS_BIN.

    There is deliberately no search of build directories. Two builds against
    different ParaView or Ascent versions give different pictures, and a
    vignette that quietly picked the newest one would bless whichever was
    lying around.
    """
    path = explicit or os.environ.get("GS_BIN", "")
    if not path:
        raise SystemExit(
            "error: no gray-scott executable. Set GS_BIN (or pass --gs-bin) to "
            "the miniapp you built: Miniapps/gray-scott/build/<preset>/gray-scott. "
            "Miniapps/gray-scott/README.md has the build steps."
        )
    path = os.path.abspath(os.path.expanduser(path))
    if not os.access(path, os.X_OK):
        raise SystemExit("error: GS_BIN={0} is not an executable file".format(path))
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
    libcatalyst-paraview.so): --catalyst-lib, then $CATALYST_LIB, then the
    ParaView the binary was built against.

    The last is the right default, not a convenience: Catalyst must load the
    ParaView whose VTK the miniapp linked, or two VTKs end up in one process
    (Miniapps/gray-scott/README.md). The build's catalyst_DIR is
    <install>/lib/cmake/catalyst-2.0, so the implementation is
    <install>/lib/catalyst.
    """
    path = explicit or os.environ.get("CATALYST_LIB", "")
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
    simulation's exit status."""
    vignette_dir = os.path.abspath(args.vignette_dir)
    name = os.path.basename(vignette_dir)
    prefix = name.split("_")[0]
    gs_bin = gs_binary(args.gs_bin)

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
        shutil.rmtree(work)
    os.makedirs(work)
    with open(os.path.join(work, RUN_MARKER), "w") as marker:
        marker.write(
            "made by In_Situ_Vignettes/common/gs_vignette.py for {0}\n".format(name)
        )

    template = os.path.join(vignette_dir, "{0}_{1}.json".format(prefix, args.variant))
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
    return status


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


def validator_args(name, description, argv=None, extend=None):
    """The shared vignette CLI (Testing/vignette_common.build_parser) plus
    what every gs validator needs: which variant, and where the run was."""
    vignette_common, _ = import_harness()

    def add(parser):
        group = parser.add_argument_group("in situ run")
        group.add_argument("--variant", choices=VARIANTS, required=True)
        group.add_argument(
            "--run-dir", required=True, help="the simulation's run directory"
        )
        group.add_argument(
            "--sim-status",
            type=int,
            default=None,
            help="the simulation's exit status, as the launcher saw it",
        )
        group.add_argument(
            "--reference-run",
            default=None,
            help="a run of the same variant on another rank count; its final "
            "image must match this one's (the seam check)",
        )
        group.add_argument(
            "--baseline-machine",
            default=os.environ.get("VV_BASELINE_MACHINE", ""),
            help="judge the final image against Testing/Baseline/<name>/ "
            "first (a renderer's own baselines), then the shared one",
        )
        if extend:
            extend(group)

    return vignette_common.parse_args(
        name, "In situ", description, extend=add, argv=argv
    )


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
        "sim_s_per_step": sum(sim) / len(sim),
        "vis_first_s": vis[0] if vis else None,
        "vis_s_per_step": (sum(vis[1:]) / len(vis[1:])) if len(vis) > 1 else None,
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


def check_baseline(ctx, verify, vignette_dir, args, image, tolerance=None):
    """Judge the final image against the blessed baseline, when there is one.

    The harness makes the same comparison on the output directory; doing it
    here too means run_local.sh and the site scripts give a complete verdict
    on their own. A per-machine baseline (Testing/Baseline/<machine>/, for a
    renderer that draws differently, as AGENTS.md describes) wins over the
    shared one. No baseline is a note, not a failure: the harness is the
    place where a missing baseline fails.
    """
    name = "{0}.png".format(ctx.name)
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
    ctx.add_metric("baseline_check", result["status"])
    return ctx.assert_true(
        "final image matches the baseline",
        not verify.is_image_failure(result["status"]),
        "{0}: {1} {2}".format(
            os.path.relpath(baseline, vignette_dir),
            result["status"],
            result.get("detail", ""),
        ),
    )


def record_run_facts(ctx, meta, perf):
    """Notes that say what ran, so a record can be traced to a build.
    Environment facts belong in notes, not metrics (AGENTS.md)."""
    backend = meta.get("backend", {})
    git = meta.get("git", {})
    mpi = meta.get("mpi", {})
    ctx.notes.append("backend: {0}".format(backend.get("version")))
    ctx.notes.append(
        "gray-scott: {0} ({1})".format(git.get("commit"), git.get("describe"))
    )
    ctx.notes.append("decomposition: {0}".format(mpi.get("decomposition")))
    ctx.notes.append("performance log: {0}".format(perf))
    if backend.get("implementation_library"):
        ctx.notes.append(
            "catalyst library: {0}".format(backend["implementation_library"])
        )


if __name__ == "__main__":
    sys.exit(main())
