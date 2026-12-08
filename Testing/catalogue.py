#!/usr/bin/env python3
#
# Visualization Vignettes
#
# catalogue.py -- the vignette catalogue (vignettes.json) and its checks
#
# vignettes.json, at the repository root, describes every vignette in a form
# people and programs can search: what it teaches, at what level, on what
# kind of data and scale, and how to run it on each site. The site's "Find a
# vignette" page reads it, and so can anyone's AI assistant, which can then
# cite a vignette that runs on these machines today instead of guessing a
# script (#171, #172).
#
# One entry per vignette number, keyed by "exNN" (or "isNN" and "gsNN" for
# the in situ vignettes), covering every tool's directory. Every field in REQUIRED is
# mandatory, and check_submission.py refuses:
#   * a vignette directory with no entry, and an entry with no directory;
#   * a missing or empty field, or a value outside its allowed set;
#   * a thumbnail that is not an image in the repository;
#   * a run command that names a script its vignette directory lacks.
#
# Standard library only, and no import of paraview or visit.
#
# Author: James Kress, <james@jameskress.com>

import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
CATALOGUE_FILE = "vignettes.json"

# Where the vignettes live, and the directory names the checks look for.
SUITE_DIRS = ("ParaView_Vignettes", "VisIt_Vignettes", "In_Situ_Vignettes")
VIGNETTE_DIR_RE = re.compile(r"^(ex|is|gs)(\d\d)_\w+$")

# field: what it means. Order is the order the "Find a vignette" page uses.
REQUIRED = (
    ("title", "a short name, as the gallery and dashboard show it"),
    ("summary", "one sentence: what the vignette does and what is checked"),
    ("level", "one of LEVELS"),
    ("tools", "{tool: vignette directory}, one per tool that has a version"),
    ("tasks", "what you can do after it, e.g. 'slice', 'read raw binary'"),
    ("data_types", "kinds of data it works on, e.g. 'structured grid'"),
    ("scale", "one of SCALES"),
    ("concepts", "the ideas it teaches, e.g. 'byte order', 'ghost cells'"),
    ("synonyms", "words people use for these tasks, for search"),
    ("thumbnail", "a baseline image in the repository, or null if it draws nothing"),
    ("run", "{tool: {site: command}}; every tool needs at least 'local'"),
)
REQUIRED_KEYS = tuple(key for key, _ in REQUIRED)
LISTS = ("tasks", "data_types", "concepts", "synonyms")
LEVELS = ("first steps", "intermediate", "HPC")
SCALES = ("laptop", "one node", "multi-node")
TOOLS = ("ParaView", "VisIt", "Conduit", "Ascent", "Catalyst")
SITES = ("local", "ibex", "shaheen")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")
# A word in a run command that names a file the vignette directory must have,
# bare ("ex01.py") or from the current directory ("./run_local.sh"). A path
# with another directory in it ("../../Scripts/run_with_display.sh") names a
# repository script, not one of the vignette's own, and is not checked.
SCRIPT_RE = re.compile(r"(?<![\w/.-])(?:\./)?([\w.-]+\.(?:py|sbat|sh))\b(?!/)")


def load(repo_root=None):
    """{id: entry}, without the "_about" note. {} when the file is missing;
    a file that does not parse raises, since a broken catalogue must not read
    as "no vignettes described"."""
    path = os.path.join(repo_root or os.path.dirname(HERE), CATALOGUE_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except FileNotFoundError:
        return {}
    if not isinstance(document, dict):
        raise ValueError("the top level must be an object of {id: entry}")
    return {k: v for k, v in document.items() if not k.startswith("_")}


def vignette_dirs(repo_root):
    """{id: [relative directory, ...]} for every vignette directory found."""
    found = {}
    for suite in SUITE_DIRS:
        base = os.path.join(repo_root, suite)
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            match = VIGNETTE_DIR_RE.match(name)
            if match and os.path.isdir(os.path.join(base, name)):
                vid = match.group(1) + match.group(2)
                found.setdefault(vid, []).append(suite + "/" + name)
    return found


def _non_empty_text(value):
    return isinstance(value, str) and value.strip() != ""


def entry_problems(repo_root, vid, entry):
    """Everything wrong with one entry, as readable sentences."""
    if not isinstance(entry, dict):
        return ["{0}: the entry must be an object".format(vid)]
    problems = []
    for key in REQUIRED_KEYS:
        if key not in entry:
            problems.append("{0}: missing field '{1}'".format(vid, key))
    for key in ("title", "summary"):
        if key in entry and not _non_empty_text(entry[key]):
            problems.append("{0}: '{1}' must be non-empty text".format(vid, key))
    for key in LISTS:
        value = entry.get(key)
        if key in entry and (
            not isinstance(value, list)
            or not value
            or not all(_non_empty_text(item) for item in value)
        ):
            problems.append(
                "{0}: '{1}' must be a non-empty list of text".format(vid, key)
            )
    if "level" in entry and entry["level"] not in LEVELS:
        problems.append(
            "{0}: level '{1}' is not one of {2}".format(
                vid, entry["level"], list(LEVELS)
            )
        )
    if "scale" in entry and entry["scale"] not in SCALES:
        problems.append(
            "{0}: scale '{1}' is not one of {2}".format(
                vid, entry["scale"], list(SCALES)
            )
        )

    tools = entry.get("tools")
    # Tools whose directory is text: only these have paths to check below. A
    # directory of another type is reported once and its run commands are
    # not resolved against it (no exception before the diagnostics print).
    usable = {}
    if "tools" in entry:
        if not isinstance(tools, dict) or not tools:
            problems.append(
                "{0}: 'tools' must be an object of {{tool: directory}}".format(vid)
            )
            tools = {}
        for tool, directory in tools.items():
            if tool not in TOOLS:
                problems.append(
                    "{0}: tool '{1}' is not one of {2}".format(vid, tool, list(TOOLS))
                )
            if not isinstance(directory, str):
                problems.append(
                    "{0}: {1} directory must be text, not {2!r}".format(
                        vid, tool, directory
                    )
                )
                continue
            usable[tool] = directory
            if not os.path.isdir(os.path.join(repo_root, directory)):
                problems.append(
                    "{0}: {1} directory '{2}' does not exist".format(
                        vid, tool, directory
                    )
                )
            elif not os.path.basename(directory).startswith(vid + "_"):
                problems.append(
                    "{0}: {1} directory '{2}' is not an {0}_ directory".format(
                        vid, tool, directory
                    )
                )
    else:
        tools = {}

    thumbnail = entry.get("thumbnail", None)
    if thumbnail is not None:
        if not isinstance(thumbnail, str) or not thumbnail.lower().endswith(
            IMAGE_EXTENSIONS
        ):
            problems.append("{0}: thumbnail must be an image path or null".format(vid))
        elif not os.path.isfile(os.path.join(repo_root, thumbnail)):
            problems.append(
                "{0}: thumbnail '{1}' does not exist".format(vid, thumbnail)
            )

    run = entry.get("run")
    if "run" in entry:
        if not isinstance(run, dict):
            problems.append(
                "{0}: 'run' must be an object of {{tool: {{site: command}}}}".format(
                    vid
                )
            )
            run = {}
        for tool in tools:
            if tool not in run:
                problems.append("{0}: no run commands for {1}".format(vid, tool))
        for tool, sites in run.items():
            if tool not in tools:
                problems.append(
                    "{0}: run commands for {1}, which has no directory".format(
                        vid, tool
                    )
                )
                continue
            if not isinstance(sites, dict) or "local" not in sites:
                problems.append(
                    "{0}: {1} needs at least a 'local' run command".format(vid, tool)
                )
                continue
            directory = usable.get(tool)
            for site, command in sites.items():
                if site not in SITES:
                    problems.append(
                        "{0}: {1} site '{2}' is not one of {3}".format(
                            vid, tool, site, list(SITES)
                        )
                    )
                if not _non_empty_text(command):
                    problems.append(
                        "{0}: {1} {2} command is empty".format(vid, tool, site)
                    )
                    continue
                # A saved ~/.visit profile can pick another VisIt install or
                # engine layout; the README's direct run passes -noconfig, and
                # so must every recipe (CodeRabbit on #237, 7 Dec 2026).
                words = command.split()
                runs_visit = any(
                    os.path.basename(word) in ("visit", "visit.exe") for word in words
                )
                if tool == "VisIt" and runs_visit and "sbatch" not in words:
                    if "-noconfig" not in words:
                        problems.append(
                            "{0}: VisIt {1} command must pass -noconfig".format(
                                vid, site
                            )
                        )
                if directory is None:
                    continue
                for script in SCRIPT_RE.findall(command):
                    if not os.path.isfile(os.path.join(repo_root, directory, script)):
                        problems.append(
                            "{0}: {1} {2} command names {3}, which {4} lacks".format(
                                vid, tool, site, script, directory
                            )
                        )
    return problems


def problems(repo_root=None):
    """Every catalogue problem in the repository, as readable sentences."""
    root = repo_root or os.path.dirname(HERE)
    try:
        entries = load(root)
    except ValueError as exc:
        return ["{0}: does not parse: {1}".format(CATALOGUE_FILE, exc)]
    found = vignette_dirs(root)
    result = []
    for vid, dirs in sorted(found.items()):
        if vid not in entries:
            result.append(
                "{0}: no entry for {1} ({2}): every vignette needs one "
                "(AGENTS.md, 'The vignette catalogue')".format(
                    CATALOGUE_FILE, vid, ", ".join(dirs)
                )
            )
            continue
        entry = entries[vid]
        tools = entry.get("tools") if isinstance(entry, dict) else None
        listed = (
            {d for d in tools.values() if isinstance(d, str)}
            if isinstance(tools, dict)
            else set()
        )
        for directory in dirs:
            if directory not in listed:
                result.append(
                    "{0}: {1} does not list {2} under 'tools'".format(
                        CATALOGUE_FILE, vid, directory
                    )
                )
    for vid, entry in sorted(entries.items()):
        if vid not in found:
            result.append(
                "{0}: entry {1} has no vignette directory".format(CATALOGUE_FILE, vid)
            )
        for problem in entry_problems(root, vid, entry):
            result.append("{0}: {1}".format(CATALOGUE_FILE, problem))
    return result


if __name__ == "__main__":
    import sys

    found = problems()
    for line in found:
        print(line)
    print(
        "{0}: {1}".format(
            CATALOGUE_FILE, "{0} problem(s)".format(len(found)) if found else "all pass"
        ),
        file=sys.stderr,
    )
    sys.exit(1 if found else 0)
