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
import errno
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
TESTING_DIR = os.path.join(REPO_ROOT, "Testing")

# ascent and catalyst draw in situ; pvti writes ParaView image files for a
# post hoc step (gs02, gs09); export is Catalyst with a script ParaView
# exports from the vignette's saved state just before the run (gs03).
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
# The launcher's exit status when it stopped with an error of its own, such as
# a refused launch: the run directory may then still hold an earlier run. The
# run_local.sh scripts know it too.
LAUNCH_REFUSED = 78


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
    if marker.get("host") != socket.gethostname() or pid == os.getpid():
        return None
    # 0 and -1 name groups of processes, 1 is no launcher.
    if not isinstance(pid, int) or pid <= 1:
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
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        raise SystemExit(
            "error: {0}={1} is not an executable file".format(source, path)
        )
    return path


# The build check (#182). Every run's metadata.json records the commit its
# gray-scott was built from (cmake/gs_build_info.cmake); the verdict compares
# it with the checkout it runs from, found much the same way, so a run of a
# build made from other gray-scott source fails instead of being judged
# against baselines it was not made for. Another commit with the same source
# passes: a merged document needs no new build. Uncommitted edits, in the
# build or in the checkout's miniapp, are noted, not failed: a developer's
# run of their own edits is the point of a local build.
GS_DIR = os.path.join("Miniapps", "gray-scott")
# What in there does not change the program, or how it is run: a change to
# it alone needs no new build. Everything else counts, the configurations
# and scripts that are installed with the program included.
GS_NOT_SOURCE = ("docs", "img", "sites", "tests")
ARCHIVE_COMMIT = os.path.join(GS_DIR, "cmake", "git_archive_commit.txt")
# A commit as a build can record it: a full hash, or a GS_SOURCE_COMMIT
# that is at least git's shortest abbreviation.
COMMIT = re.compile(r"[0-9a-f]{7,64}")
# Written by the launcher after the simulation: what the record says about
# the build. The regression suite copies commit, modules and install (#184).
BUILD_RECORD = "gs_build.json"


def _commit(value):
    """A recorded commit, lower case, or None for anything that is not one
    ("unknown", empty, missing, a tag name)."""
    value = str(value or "").strip().lower()
    return value if COMMIT.fullmatch(value) else None


def _same_commit(a, b):
    """Whether two recorded commits are the same; never for an unknown one.
    A short hash matches the full one it starts."""
    a, b = _commit(a), _commit(b)
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


# Variables that point git at a repository or its objects from anywhere (a
# git hook, a dotfiles wrapper): git's answers would be that repository's,
# not the tree's (`git rev-parse --local-env-vars`, less the two that only
# carry configuration, such as a CI container's safe.directory where git
# honours it from there: GIT_CONFIG_COUNT and GIT_CONFIG_PARAMETERS).
GIT_LOCATING = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_CONFIG",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_INTERNAL_SUPER_PREFIX",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
)
# Variables that change how git reads the paths it is given.
GIT_PATHSPECS = (
    "GIT_GLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
    "GIT_LITERAL_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
)
# A file every gray-scott source tree has, relative to the miniapp.
GS_OWN_FILE = "cmake/gs_build_info.cmake"


def _git_run(directory, *args):
    """(output, error) of git in a directory: output is None when git fails
    or is missing, and error is git's own first line about it. git finds
    the repository from the directory alone, and speaks English. No optional
    locks: a verdict must never hold .git/index.lock in a clone someone is
    committing in (git before 2.15 ignores this). No network: a partial
    clone would fetch what it lacks, and a compute node may have no way out
    (GIT_ALLOW_PROTOCOL allows none; newer git has GIT_NO_LAZY_FETCH too).
    Commits as they were made, not what `git replace` puts in their place."""
    drop = GIT_LOCATING + GIT_PATHSPECS
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(GIT_OPTIONAL_LOCKS="0", LC_ALL="C", GIT_NO_REPLACE_OBJECTS="1")
    env.update(GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")
    try:
        proc = subprocess.run(
            ["git", "-C", directory] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        return None, "cannot run git: {0}".format(exc)
    if proc.returncode != 0:
        # git's answer is its "fatal:" or "error:" line, which the callers
        # classify by how it begins; a warning may come first (an
        # unreadable ~/.gitconfig, say) and is kept after it, in brackets,
        # as it may name what to fix.
        lines = proc.stderr.strip().splitlines()
        answers = [line for line in lines if line.startswith(("fatal:", "error:"))]
        if not lines:
            return None, "git exited {0}".format(proc.returncode)
        if not answers:
            return None, lines[0]
        before = lines[: lines.index(answers[0])]
        warned = [line for line in before if line.startswith("warning:")]
        if warned:
            return None, "{0} [after {1}]".format(answers[0], warned[0])
        return None, answers[0]
    return proc.stdout, ""


def _git(directory, *args):
    """git's output in a directory, or None when git fails or is missing."""
    return _git_run(directory, *args)[0]


def _git_owns(directory):
    """How git stands to the tree in directory, and why: ("owned", "") when
    the commit git checks out holds the miniapp's own build script at this
    directory's path, so that git's answers there are this tree's;
    ("unknown", reason) when git knows nothing of the tree (git missing, no
    repository, or one whose HEAD does not hold it, with or without a commit
    of its own), so that GS_SOURCE_COMMIT may name the commit; ("unborn",
    reason) when git has the tree staged but no commit yet; ("refused",
    git's reason) for anything else, such as "dubious ownership", an index
    git cannot read, or a .git link to a repository that is gone. A tree copied into another, unrelated
    checkout is found by git, but that checkout's HEAD does not hold it: one
    of its other files committed there, or the script itself only staged,
    does not make it so. cmake/gs_build_info.cmake and the Shaheen
    build-provenance.sh apply the same rule to the build. git's messages are
    told apart by how they begin, never by words anywhere in them: they
    carry the repository's path, which may contain any words."""
    untracked = (
        "the git checkout around this tree has no commit holding this "
        "tree's " + GS_OWN_FILE
    )
    out, err = _git_run(directory, "ls-tree", "--name-only", "HEAD", "--", GS_OWN_FILE)
    if out is None:
        if err.lower().startswith("fatal: not a valid object name head"):
            # No commit yet: git has the tree staged (a refusal to name a
            # commit), or does not track it at all (none of its business),
            # or cannot read its index (a refusal, in git's own words).
            staged, said = _git_run(
                directory, "ls-files", "--error-unmatch", "--", GS_OWN_FILE
            )
            if staged is not None:
                return "unborn", err
            if said.startswith(
                "error: pathspec '{0}' did not match".format(GS_OWN_FILE)
            ):
                return "unknown", untracked
            return "refused", _in_repository(directory, said)
        return ("unknown" if _git_has_no_say(err) else "refused"), err
    if not out.strip():
        # HEAD does not hold the tree. ls-tree never reads the index, so ask
        # git to read it too: an index git cannot read is a refusal (it may
        # hold the tree), as with no commit yet above.
        index, said = _git_run(directory, "ls-files", "--", GS_OWN_FILE)
        if index is None:
            return "refused", _in_repository(directory, said)
        return "unknown", untracked
    return "owned", ""


def _in_repository(directory, said):
    """git's reason, with the repository it is about: git names the index
    relative to the repository's top, which may be a checkout around the
    tree rather than the tree's own."""
    top = (_git(directory, "rev-parse", "--show-toplevel") or "").strip()
    return "{0} (in the git repository at {1})".format(said, top) if top else said


def _git_has_no_say(said):
    """Whether git's message, by how it begins, means it found no
    repository at all (or could not be run), so that GS_SOURCE_COMMIT may
    name the commit. "not a git repository (or any of the parent
    directories)" is git finding none; "not a git repository: <path>" is a
    .git link to a repository that is gone, which git knows of and cannot
    read. A refusal (such as "dubious ownership") is not: git knows the
    repository and will not say, and a GS_SOURCE_COMMIT left over from an
    export build must not stand in."""
    return said.startswith("cannot run git") or said.lower().startswith(
        "fatal: not a git repository (or any"  # git 1.8 says "Not a git ..."
    )


def _exported_commit(checkout):
    """The commit a git archive export of the tree carries, or None: a
    checkout keeps the unexpanded placeholder."""
    try:
        with open(
            os.path.join(checkout, ARCHIVE_COMMIT), encoding="utf-8", errors="replace"
        ) as handle:
            exported = handle.readline().strip()
    except OSError:
        return None
    return exported if COMMIT.fullmatch(exported) else None


def checkout_commit(checkout=REPO_ROOT):
    """The commit of the checkout the verdict runs from, found much as
    cmake/gs_build_info.cmake finds the build's: an exported tree's
    git_archive_commit.txt, else git (when its HEAD holds the miniapp's
    cmake/gs_build_info.cmake), else, when git knows nothing of the tree,
    GS_SOURCE_COMMIT. None when none of them says, or git refuses: unlike
    the build, which takes GS_SOURCE_COMMIT whenever git gives no commit,
    so that a stale value cannot stand in for the checkout as well."""
    exported = _exported_commit(checkout)
    if exported:
        return exported
    gs = os.path.join(checkout, GS_DIR)
    kind, _ = _git_owns(gs)
    if kind == "owned":
        return (_git(gs, "rev-parse", "HEAD") or "").strip() or None
    if kind == "unknown":
        return os.environ.get("GS_SOURCE_COMMIT") or None
    return None


def _changed_files(directory, old, new):
    """The files under directory that differ between two commits, relative
    to it. Which of them matter is decided here, not by git's exclude
    patterns: git has those only since 1.9."""
    options = ("-r", "-z", "--name-only", "--no-renames", "--relative")
    out, said = _git_run(directory, "diff-tree", *(options + (old, new, "--", ".")))
    if out is None:
        raise ValueError(said)
    return [name for name in out.split("\0") if name]


def _edited_files(directory):
    """The tracked files under directory with uncommitted edits, relative to
    it. By git status, which leaves the index alone when it is told to take
    no optional locks; git diff writes it even then."""
    out, said = _git_run(
        directory, "status", "--porcelain", "-z", "--untracked-files=no", "--", "."
    )
    if out is None:
        raise ValueError(said)
    # Each entry is "XY <name>", the name from the repository's top; a
    # renamed file's old name is an entry of its own, without the "XY ".
    top = (_git(directory, "rev-parse", "--show-prefix") or "").strip("\n")
    names, entries = [], iter(out.split("\0"))
    for entry in entries:
        names.append(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:
            names.append(next(entries, ""))
    return [name[len(top) :] for name in names if name.startswith(top) and name]


def _is_source(name):
    """Whether gray-scott is built from this file of the miniapp."""
    return not (
        name.split("/")[0] in GS_NOT_SOURCE
        or name.endswith(".md")
        or name == ".gitignore"
    )


def _sites_built_otherwise(names):
    """The sites among these files whose build may differ: a file directly
    in a site's directory (its modules, build scripts, configuration) or in
    its patches/; not its tests, documents or experiments."""
    found = set()
    for name in names:
        parts = name.split("/")
        if parts[0] != "sites" or len(parts) < 3 or name.endswith(".md"):
            continue
        if len(parts) == 3 or parts[2] == "patches":
            found.add("/".join(parts[:2]))
    return sorted(found)


def _commits_named(directory, commit):
    """The commits this clone has whose hash starts with commit. By the
    hash alone: `git rev-parse <commit>` would take a branch or a tag of
    that name first, and fetch a commit that a partial clone lacks."""
    found = _git(directory, "rev-parse", "--disambiguate=" + commit) or ""
    return [
        full
        for full in sorted(set(found.split()))  # old git may repeat one
        if (_git(directory, "cat-file", "-t", full) or "").strip() == "commit"
    ]


def _compare_source(checkout, built, head):
    """(why not, notes) for a build of another commit than the checkout's:
    why not is None when git shows the same gray-scott source in both, and
    notes then name the sites whose build scripts differ."""
    gs = os.path.join(checkout, GS_DIR)
    if _exported_commit(checkout) or _git_owns(gs)[0] != "owned":
        return (
            "this tree has no git history to compare the two commits' "
            "gray-scott source with, so they must be the same",
            [],
        )
    commits = _commits_named(gs, built)
    if not commits:
        return (
            "this clone does not have commit {0}, so their gray-scott source "
            "cannot be compared (git fetch may bring it, git fetch "
            "--unshallow in a shallow clone)".format(built[:12]),
            [],
        )
    if len(commits) > 1:
        return (
            "{0} commits start with {1}, so their gray-scott source cannot "
            "be compared (a build's GS_SOURCE_COMMIT is best the whole "
            "hash)".format(len(commits), built[:12]),
            [],
        )
    try:
        changed = _changed_files(gs, commits[0], head)
    except ValueError as exc:
        return (
            "git cannot compare their gray-scott source ({0}; git diff --stat "
            "{1} {2} fetches what a partial clone lacks)".format(
                exc, built[:12], head[:12]
            ),
            [],
        )
    source = [name for name in changed if _is_source(name)]
    if source:
        return "their gray-scott source differs ({0})".format(_some(source)), []
    sites = _sites_built_otherwise(changed)
    if sites:
        return None, [
            "the site build scripts differ between commit {0}, which "
            "gray-scott was built from, and this checkout ({1}): if yours is "
            "among them, the build may use other modules or another "
            "ParaView".format(built[:12], ", ".join(sites))
        ]
    return None, []


def _some(names, most=3):
    """The first few names, and how many more there are."""
    more = len(names) - most
    return ", ".join(names[:most]) + (" and {0} more".format(more) if more > 0 else "")


def check_build(meta, checkout=REPO_ROOT):
    """(ok, detail, notes) for one run: ok when its metadata.json records
    the checkout's commit, or one with the same gray-scott source; detail
    says which, or why not; notes name what does not fail the check:
    uncommitted edits, and sites whose build scripts differ."""
    git = meta.get("git") if isinstance(meta, dict) else None
    git = git if isinstance(git, dict) else {}
    built = git.get("commit")
    if not _commit(built):
        return (
            False,
            "the run's metadata.json does not record which commit gray-scott "
            "was built from (commit {0!r}), so it cannot be checked against "
            "this checkout. Build it from a git checkout or a git archive "
            "export (or set GS_SOURCE_COMMIT when building), then run "
            "again.".format(built),
            [],
        )
    head = checkout_commit(checkout)
    if not _commit(head):
        # git's own reason: "not a git repository", a refusal such as
        # "dubious ownership" for a clone another account owns, or that the
        # tree is not one git's HEAD holds (a copy inside another checkout).
        kind, said = _git_owns(os.path.join(checkout, GS_DIR))
        if kind == "owned":
            said = _git_run(os.path.join(checkout, GS_DIR), "rev-parse", "HEAD")[1]
        if head:
            how = "GS_SOURCE_COMMIT={0!r} is not a commit hash: set it to the commit".format(
                head
            )
        elif kind in ("owned", "unborn"):
            how = "git tracks this tree but names no commit: commit it"
        elif kind == "unknown":
            how = "set GS_SOURCE_COMMIT to it"
        else:
            how = "fix what git reports"
            if said.startswith("fatal: detected dubious ownership"):
                # safe.directory takes the repository's top, the path git
                # names.
                # git's own quoted path only, not a warning kept after it.
                top = re.match(
                    r"fatal: detected dubious ownership in repository at "
                    r"'(.*)'(?: \[after |$)",
                    said,
                )
                how += " (git config --global --add safe.directory {0})".format(
                    shlex.quote(top.group(1) if top else os.path.abspath(checkout))
                )
        return (
            False,
            "cannot tell which commit this checkout is (git: {0}; and {1} is "
            "not filled in): {2} and run the verdict again.".format(
                said or "no commit", ARCHIVE_COMMIT, how
            ),
            [],
        )
    detail, notes = "built from {0}".format(_commit(built)[:12]), []
    if not _same_commit(built, head):
        why_not, notes = _compare_source(checkout, _commit(built), _commit(head))
        if why_not:
            return (
                False,
                "gray-scott was built from {0}, but this checkout is at {1}, "
                "and {2}. Rebuild gray-scott from this checkout with your "
                "site's build script (Miniapps/gray-scott/sites/<site>/), or "
                "run from a checkout of the build's commit (git checkout {0}), "
                "and run again.".format(
                    _commit(built)[:12], _commit(head)[:12], why_not
                ),
                [],
            )
        detail += "; this checkout is at {0}, with the same gray-scott source".format(
            _commit(head)[:12]
        )
    if git.get("dirty"):
        # The build's git status has no path (cmake/gs_build_info.cmake), so
        # the edits may be anywhere, the miniapp's sources or not.
        notes.append(
            "gray-scott was built with uncommitted edits somewhere in the "
            "repository ({0}): if any were to the miniapp, this run is of "
            "those edits, not of commit {1} alone".format(
                git.get("describe"), _commit(built)[:12]
            )
        )
    # Tracked files only, as the build decides "dirty"; and only the
    # miniapp's source. An export, or a copy git does not track, has no git
    # of its own: any git found is an enclosing checkout's.
    gs = os.path.join(checkout, GS_DIR)
    edited = []
    if not _exported_commit(checkout) and _git_owns(gs)[0] == "owned":
        try:
            edited = _edited_files(gs)
        except ValueError as exc:
            notes.append(
                "git cannot say whether this checkout's {0} has uncommitted "
                "edits ({1})".format(GS_DIR.replace(os.sep, "/"), exc)
            )
    if any(_is_source(name) for name in edited):
        notes.append(
            "this checkout has uncommitted edits to {0} sources, which the "
            "build may not have".format(GS_DIR.replace(os.sep, "/"))
        )
    return True, detail, notes


def _open_file(path, *mode):
    """open() for reading a file of an install, which can change while a run
    uses it: anything but a regular file is an OSError. A named pipe in its
    place would otherwise block the open for ever."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "not a regular file", path)
    return open(fd, *mode)


def _file_sha256(path):
    """The SHA-256 of a file, or None if it cannot be read."""
    digest = hashlib.sha256()
    try:
        with _open_file(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def _is_this_build(data, binary, commit, digest):
    """Whether one build-provenance.json describes the build of this binary,
    whose SHA-256 is digest (None: unknown, so no record is its)."""
    if not isinstance(data, dict) or data.get("component") not in (None, "gray-scott"):
        return False
    source = data.get("source")
    recorded = source.get("commit") if isinstance(source, dict) else None
    if not _same_commit(commit, recorded):
        return False
    # The record lists what it installed, by file name: the binary's own
    # digest decides, whatever was copied or chmodded since. A record
    # without the list (one written before it) cannot show it is this
    # binary's: another install of the same commit could have written it.
    # An unreadable binary has no digest, and matches nothing.
    programs = data.get("programs")
    if not isinstance(programs, dict):
        return False
    return digest is not None and programs.get(os.path.basename(binary)) == digest


def install_records(binary):
    """Each build-provenance.json in the binary's directory and its parent
    (where the site build scripts write it), nearest first, as (path,
    contents)."""
    directory = os.path.dirname(binary)
    records = []
    for d in (directory, os.path.dirname(directory)):
        path = os.path.join(d, "build-provenance.json")
        try:
            records.append((path, read_json(path)))
        except (OSError, ValueError):
            continue
    return records


def _build_record(binary, commit, digest, records):
    """The one of records (install_records) that is this build's, as (path,
    contents); (None, {}) when there is none. A record is this build's when
    it names gray-scott (or no component, as older ones do), records the
    same source commit, and lists the binary's SHA-256 (digest) under its
    file name in its programs. A build that does not know its commit has
    none."""
    if _commit(commit):
        for path, data in records:
            if _is_this_build(data, binary, commit, digest):
                return path, data
    return None, {}


def build_facts(binary, work, launched, records):
    """gs_build.json's contents: the commit, describe and dirty state the
    run's metadata.json records (null when the simulation wrote none), the
    binary's directory, and the module set of the build's own
    build-provenance.json (its path in "provenance"), null where it has
    none. binary is the file that was launched (resolved before the
    launch); launched is its SHA-256 then: a binary whose contents changed
    since is not the one that ran, and no record is claimed for it. Only
    the contents count, so a chmod or a new hard link changes nothing.
    records are the install's at the launch (install_records): another
    install of the same bytes during the run may have other modules."""
    try:
        meta = read_json(os.path.join(perf_record(work), "metadata.json"))
    except (RuntimeError, OSError, ValueError):
        meta = {}
    git = meta.get("git") if isinstance(meta, dict) else None
    git = git if isinstance(git, dict) else {}
    install = os.path.dirname(binary)
    digest = launched if _file_sha256(binary) == launched else None
    provenance, data = _build_record(binary, git.get("commit"), digest, records)
    return {
        "commit": git.get("commit"),
        "describe": git.get("describe"),
        "dirty": git.get("dirty"),
        "install": install,
        "provenance": provenance,
        "modules": data.get("modules"),
    }


def write_json(path, value, indent=None):
    """Write JSON through a temporary file, so a reader (or a launch killed
    mid-write) never sees half a file."""
    with open(path + ".tmp", "w") as handle:
        json.dump(value, handle, indent=indent)
    os.replace(path + ".tmp", path)


def _cmake_cache_value(build_dir, key):
    """One value from the CMakeCache.txt beside the binary, or None."""
    cache = os.path.join(build_dir, "CMakeCache.txt")
    try:
        with _open_file(cache) as handle:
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
        cmake_dir = _cmake_cache_value(
            os.path.dirname(os.path.realpath(gs_bin)), "catalyst_DIR"
        )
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
        vtk_dir = _cmake_cache_value(
            os.path.dirname(os.path.realpath(gs_bin)), "VTK_DIR"
        )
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
    # A directory passes os.access too, and would fail only after the last
    # run is gone.
    if not (path and os.path.isfile(path) and os.access(path, os.X_OK)):
        raise SystemExit(
            "error: cannot find {0} from the ParaView gray-scott was built "
            "against{1}. Set GS_PVBATCH.".format(
                tool, ": {0} is not an executable file".format(path) if path else ""
            )
        )
    return os.path.abspath(path)


# ---------------------------------------------------------------------------
# Launching
# ---------------------------------------------------------------------------
def run_settings(template, overrides):
    """A settings template's contents with some keys replaced.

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
    return settings


def launcher_command(launcher, ranks):
    """The MPI launcher as a list: "mpiexec" -> mpiexec -n R; "srun" ->
    srun -n R; anything else is used as given with {ranks} filled in."""
    if launcher in ("mpiexec", "mpirun"):
        return [launcher, "-n", str(ranks)]
    if launcher == "srun":
        return ["srun", "-n", str(ranks)]
    return shlex.split(launcher.format(ranks=ranks))


def refuse_if_running(work, doing):
    """Stop when another launch is still using a run directory."""
    owner = run_owner(work)
    if owner:
        raise SystemExit(
            "error: {0} belongs to a launch that is still running (process "
            "{1}); refusing to {2}".format(work, owner, doing)
        )


def mark_run(work, name):
    """Say which launch is using a run directory (see run_owner). Written in
    place, not through write_json: a launch killed before the marker has its
    name would leave a directory no later launch may replace."""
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


def find_launcher(launcher, ranks):
    """launcher_command() for a launch from another directory. One that
    cannot be found is refused here, not after the last run is gone."""
    command = launcher_command(launcher, ranks)
    found = shutil.which(command[0]) if command else None
    if not found:
        raise SystemExit(
            "error: the launcher {0!r} is not a program that can be run. Set "
            "GS_LAUNCHER, or load the MPI's module (GS_LAUNCHER=env runs one "
            "rank without a launcher).".format(launcher)
        )
    if not os.path.isabs(found):
        # The run starts in the run directory.
        command[0] = os.path.abspath(found)
    return command


def prepare_and_run(args):
    """Set up one run directory and run the simulation in it. Returns the
    simulation's exit status, or for the export variant the export's when it
    wrote no script (then the simulation does not run)."""
    vignette_dir = os.path.abspath(args.vignette_dir)
    name = os.path.basename(vignette_dir)
    prefix = name.split("_")[0]
    gs_bin = gs_binary(args.gs_bin, args.variant)
    # The binary is resolved once, here: a symlink repointed while the run
    # is on must change neither the build the record describes nor the
    # ParaView the Catalyst, export and post hoc steps load (#182).
    ran = os.path.realpath(gs_bin)

    # Everything that can refuse the launch comes before the last run's
    # directory is deleted: its results would be gone for nothing.
    work = os.path.abspath(args.work)
    template = os.path.join(
        vignette_dir, "{0}_{1}.json".format(prefix, backend(args.variant))
    )
    overrides = {"perf_dir": "perf"}
    actions = pvbatch = export = None
    if args.variant == "ascent":
        actions = os.path.join(vignette_dir, "{0}_actions.yaml".format(prefix))
        if not os.path.isfile(actions):
            raise SystemExit("error: no {0}".format(actions))
    elif args.variant == "catalyst":
        overrides["catalyst_script_path"] = os.path.join(
            vignette_dir, "{0}_catalyst.py".format(prefix)
        )
        overrides["catalyst_lib_path"] = catalyst_library_dir(ran, args.catalyst_lib)
    elif args.variant == "export":
        overrides["catalyst_lib_path"] = catalyst_library_dir(ran, args.catalyst_lib)
        export = plan_export(args, ran, vignette_dir, prefix, work)
        overrides["catalyst_script_path"] = export["script"]
    for item in args.set or ():
        key, _, value = item.partition("=")
        try:
            overrides[key] = json.loads(value)
        except ValueError:
            raise SystemExit(
                "error: --set {0}: the value is JSON, so quote a string: "
                "--set '{1}=\"{2}\"'".format(item, key, value)
            )
    settings = run_settings(template, overrides)
    # The verdict would refuse such a run's record after the simulation.
    try:
        perf_base(work, settings)
    except RuntimeError as exc:
        raise SystemExit("error: {0}".format(exc))
    if args.variant == "pvti" and os.path.isfile(posthoc_script(vignette_dir)):
        pvbatch = paraview_tool(ran, "pvbatch", args.pvbatch, args.catalyst_lib)
    launcher = find_launcher(args.launcher, args.ranks)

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
        refuse_if_running(
            work,
            "delete its evidence. Wait for it, or give this run another "
            "directory (GS_OUTPUT).",
        )
        shutil.rmtree(work)
    os.makedirs(work)
    mark_run(work, name)

    if actions:
        shutil.copy(actions, os.path.join(work, ASCENT_ACTIONS_NAME))
    with open(os.path.join(work, "settings.json"), "w") as handle:
        json.dump(settings, handle, indent=4)
        handle.write("\n")

    if export:
        status = export_catalyst_script(name, export, work)
        if status != 0:
            # No script, nothing to run: the verdict reads export_launch.json.
            return status

    # Its contents, to tell whether what is there after the run is what ran,
    # and the install's records: a reinstall during the run replaces them.
    launched = _file_sha256(ran)
    records = install_records(ran)
    command = launcher + [ran, "--settings-file=settings.json"]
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
    write_json(os.path.join(work, LAUNCH_RECORD), {"status": status})
    # The build behind the run, for the record (#182); the verdict checks
    # the commit, the regression suite copies these fields (#184).
    try:
        write_json(
            os.path.join(work, BUILD_RECORD),
            build_facts(ran, work, launched, records),
            1,
        )
    except OSError as exc:
        # The run itself is good: say so, and let the verdict go on (the
        # suite's record then has no build fields).
        print(
            "[{0}] warning: could not write {1}: {2}".format(name, BUILD_RECORD, exc),
            file=sys.stderr,
        )

    # A post hoc step, for a vignette that has one (gs02, gs09): read the
    # files the simulation wrote and draw or count from them, on the same
    # ranks.
    if pvbatch and status == 0:
        status = launch_posthoc(vignette_dir, work, launcher, pvbatch, args.ranks)
    return status


def posthoc_script(vignette_dir):
    prefix = os.path.basename(vignette_dir).split("_")[0]
    return os.path.join(vignette_dir, "{0}_posthoc.py".format(prefix))


def launch_posthoc(vignette_dir, work, launcher, pvbatch, ranks, look=None):
    """Run the vignette's post hoc script with pvbatch on the files in a run
    directory; returns its exit status. The status, the ranks and the wall
    time, measured here so it includes starting ParaView, go to
    posthoc_launch.json for the verdict. A vignette that draws its files in
    several ways (gs12) names a `look`: the script gets it as --look, and the
    record is posthoc_<look>_launch.json."""
    name = os.path.basename(vignette_dir)
    label = "posthoc_" + look if look else "posthoc"
    command = launcher + [
        pvbatch,
        "--force-offscreen-rendering",
        posthoc_script(vignette_dir),
        "--run-dir",
        work,
    ]
    if look:
        command += ["--look", look]
    record = os.path.join(work, label + "_launch.json")
    # An earlier launch's record must not vouch for this one if it is killed.
    if os.path.exists(record):
        os.remove(record)
    print("[{0}] post hoc: {1}".format(name, " ".join(shlex.quote(c) for c in command)))
    sys.stdout.flush()
    start = time.time()
    with open(os.path.join(work, label + ".log"), "w") as log:
        status = subprocess.call(
            command, cwd=work, stdout=log, stderr=subprocess.STDOUT
        )
    wall = time.time() - start
    write_json(
        record, {"status": status, "wall_s": wall, "pvbatch": pvbatch, "ranks": ranks}
    )
    print("[{0}] post hoc exit status {1}, {2:.1f} s".format(name, status, wall))
    return status


def posthoc_only(args):
    """Draw from a finished run again, without running the simulation."""
    if args.set:
        raise SystemExit(
            "error: --set changes the simulation's settings, and "
            "--posthoc-look runs no simulation"
        )
    vignette_dir = os.path.abspath(args.vignette_dir)
    work = os.path.abspath(args.work)
    record = os.path.join(work, LAUNCH_RECORD)
    if not (os.path.isfile(os.path.join(work, RUN_MARKER)) and os.path.isfile(record)):
        raise SystemExit(
            "error: {0} is not a finished gs run directory; run the simulation "
            "first".format(work)
        )
    name = os.path.basename(vignette_dir)
    made_by = read_json(os.path.join(work, RUN_MARKER)).get("vignette")
    if made_by != name:
        raise SystemExit(
            "error: {0} is a run of {1}, not of {2}".format(work, made_by, name)
        )
    if read_json(record).get("status") != 0:
        raise SystemExit(
            "error: the simulation in {0} failed; there is nothing to draw "
            "from".format(work)
        )
    if not re.match(r"[a-z0-9]+$", args.posthoc_look):
        raise SystemExit(
            "error: --posthoc-look {0!r}: a name of small letters and "
            "digits".format(args.posthoc_look)
        )
    ran = os.path.realpath(gs_binary(args.gs_bin, args.variant))
    pvbatch = paraview_tool(ran, "pvbatch", args.pvbatch, args.catalyst_lib)
    launcher = find_launcher(args.launcher, args.ranks)
    # Marked as in use, so that a sweep started now on this host does not
    # delete the files pvbatch is reading (run_owner sees no other host's).
    refuse_if_running(work, "draw in it. Wait for it.")
    mark_run(work, name)
    return launch_posthoc(
        vignette_dir, work, launcher, pvbatch, args.ranks, args.posthoc_look
    )


def plan_export(args, ran, vignette_dir, prefix, work):
    """The export variant's first step, to be run by export_catalyst_script():
    <prefix>_export.py in pvbatch loads the vignette's saved ParaView state
    (<prefix>_pipeline.pvsm) and writes a Catalyst script into the run
    directory, through the same function the GUI's File > Save Catalyst State
    calls. A missing file, pvbatch or launcher refuses the launch here, while
    the last run's directory is still there.

    One rank, through the site launcher: pvbatch started bare on a compute
    node may not start MPI. The cluster scripts' launchers pin one node
    today; a multi-node configuration (#188) needs its own one-node launcher
    here, or srun is asked for 1 task on several nodes."""
    exporter = os.path.join(vignette_dir, "{0}_export.py".format(prefix))
    state = os.path.join(vignette_dir, "{0}_pipeline.pvsm".format(prefix))
    script = os.path.join(work, "{0}_catalyst.py".format(prefix))
    missing = [p for p in (exporter, state) if not os.path.isfile(p)]
    if missing:
        raise SystemExit(
            "error: the export variant needs {0}; {1} has no export step".format(
                " and ".join(missing), os.path.basename(vignette_dir)
            )
        )
    pvbatch = paraview_tool(ran, "pvbatch", args.pvbatch, args.catalyst_lib)
    command = find_launcher(args.launcher, 1) + [
        pvbatch,
        "--force-offscreen-rendering",
        exporter,
        "--state",
        state,
        "--output",
        script,
    ]
    return {"command": command, "pvbatch": pvbatch, "state": state, "script": script}


def export_catalyst_script(name, export, work):
    """Run the export plan_export() prepared. Returns 0 when it wrote the
    script, else pvbatch's exit status, or 1 for a pvbatch that exits 0
    without writing one or could not be started. The status, wall time and
    script go to export_launch.json for the verdict."""
    command = export["command"]
    print("[{0}] export: {1}".format(name, " ".join(shlex.quote(c) for c in command)))
    sys.stdout.flush()
    status = error = None
    start = time.time()
    try:
        with open(os.path.join(work, "export.log"), "w") as log:
            status = subprocess.call(
                command, cwd=work, stdout=log, stderr=subprocess.STDOUT
            )
    except OSError as exc:  # a launcher script whose interpreter is gone, say
        error = "cannot run the export ({0}): {1}".format(command[0], exc)
        print("[{0}] error: {1}".format(name, error), file=sys.stderr)
    wall = time.time() - start
    written = status == 0 and os.path.isfile(export["script"])
    record = {
        "status": status,
        "wall_s": wall,
        "pvbatch": export["pvbatch"],
        "state": export["state"],
        "script": export["script"] if written else None,
    }
    if error:
        record["error"] = error
    write_json(os.path.join(work, EXPORT_RECORD), record)
    print(
        "[{0}] export exit status {1}, {2:.1f} s, script {3}".format(
            name, status, wall, record["script"] or "not written"
        )
    )
    return 0 if written else status or 1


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
        "--needs-pvbatch",
        action="store_true",
        help="a --posthoc-look follows this run: refuse to start it, and keep "
        "the last one, when there is no pvbatch for that",
    )
    parser.add_argument(
        "--posthoc-look",
        metavar="LOOK",
        help="run no simulation: draw from the finished run in --work, with "
        "the post hoc script's --look LOOK",
    )
    parser.add_argument(
        "--set",
        action="append",
        metavar="KEY=JSON",
        help="replace a settings key, e.g. --set L=128 (value parsed as JSON)",
    )
    args = parser.parse_args(argv)
    try:
        if args.posthoc_look is not None:
            status = posthoc_only(args)
        else:
            if args.needs_pvbatch:
                ran = os.path.realpath(gs_binary(args.gs_bin, args.variant))
                paraview_tool(ran, "pvbatch", args.pvbatch, args.catalyst_lib)
            status = prepare_and_run(args)
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return LAUNCH_REFUSED
    except Exception:
        traceback.print_exc()
        return LAUNCH_REFUSED
    return 1 if status == LAUNCH_REFUSED else status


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
    """The run's performance log directory: the one directory under the
    run's perf_dir (its settings.json's, relative to the run directory, else
    "perf") that holds metadata.json. More than one means the run directory
    was reused, and its numbers cannot be told apart. A perf_dir outside the
    run directory is refused (perf_base)."""
    base = perf_base(run_dir)
    found = sorted(glob.glob(os.path.join(glob.escape(base), "*", "metadata.json")))
    if len(found) != 1:
        raise RuntimeError(
            "expected one performance record under {0}, found {1}".format(
                base, len(found)
            )
        )
    return os.path.dirname(found[0])


def perf_base(run_dir, settings=None):
    """The run's perf_dir (its settings.json's, relative to the run
    directory, else "perf"), refused (RuntimeError) when outside the run
    directory: the launcher clears the run directory, not what is outside
    it, so an earlier run's record could be there. With settings, those of
    a run whose directory is still to be made: a relative perf_dir is then
    judged by its path alone, not by links an earlier run's directory holds."""
    perf_dir = "perf"
    new = settings is not None
    try:
        if not new:
            settings = read_json(os.path.join(run_dir, "settings.json"))
        if isinstance(settings, dict) and isinstance(settings.get("perf_dir"), str):
            perf_dir = settings["perf_dir"] or "perf"
    except (OSError, ValueError):
        pass
    base = os.path.join(run_dir, perf_dir)
    inside = os.path.realpath(run_dir)
    if new and not os.path.isabs(perf_dir):
        real = os.path.normpath(os.path.join(inside, perf_dir))
    else:
        real = os.path.realpath(base)
    if real != inside and not real.startswith(inside.rstrip(os.sep) + os.sep):
        raise RuntimeError(
            "the run's perf_dir {0} is outside the run directory {1}".format(
                perf_dir, run_dir
            )
        )
    return base


def read_json(path):
    """A JSON file's contents. Nesting deeper than Python's recursion limit
    is unreadable like invalid JSON: ValueError, not RecursionError."""
    with _open_file(path) as handle:
        try:
            return json.load(handle)
        except RecursionError:
            raise ValueError("{0}: nested too deeply to read".format(path))


def step_maxima(perf_dir, timers=("compute_step", "write_step")):
    """{step: {"ranks": n, "backend_bytes": max, timer: max, ...}} from
    steps/node_*.jsonl (or rank_*.jsonl), reduced while reading.

    Only the per-step maxima are kept: at 8 Shaheen nodes a 1000-step run is
    about 1.5 million records, too many to hold as dictionaries.
    """
    steps = {}
    rss = 0.0
    for path in sorted(
        glob.glob(os.path.join(glob.escape(perf_dir), "steps", "*.jsonl"))
    ):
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
    if status == LAUNCH_REFUSED:
        # What the run directory holds is an earlier run, if anything.
        reason = "the launch stopped with an error; the launcher's output says why"
        ctx.assert_true("{0}: simulation exited cleanly".format(variant), False, reason)
        raise RuntimeError(
            "{0} did not run, so there is nothing to judge: {1}".format(variant, reason)
        )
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
    # A build from other gray-scott source than the checkout's (#182).
    matches, detail, notes = check_build(meta)
    ctx.assert_true(
        "{0}: the build matches the checkout".format(variant), matches, detail
    )
    for note in notes:
        ctx.warn("{0}: {1}".format(variant, note))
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
    return sorted(
        glob.glob(os.path.join(glob.escape(run_dir), pattern)), key=_image_order
    )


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
