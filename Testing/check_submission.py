#!/usr/bin/env python3
#
# Visualization Vignettes
#
# check_submission.py -- the checks a pull request of results must pass
#
# A site contributes its results as history files,
# <suite>/<vignette>/Testing/performance_metrics_<configuration>.json, and
# optionally its own image baselines, <suite>/<vignette>/Testing/Baseline/
# <configuration>/. This checks them before they reach the dashboard, which
# would otherwise skip a file it cannot read and publish whatever name it is
# given.
#
# Every history file, always:
#   * it sits in a vignette's Testing/ directory and parses as one JSON
#     object of {ISO-8601 timestamp: record}
#   * every record names the vignette whose directory it is in
#   * its configuration name is a public one: letters, digits, '.', '_'
#     and '-', and not a host name (Testing/dashboard.py, PUBLIC_NAMES)
#
# Records that are new against --base (what a pull request adds):
#   * metrics_schema is at least MIN_COMPARABLE_SCHEMA (Testing/metrics.py)
#   * run_id is set, execution_time is a number, run_succeeded is a boolean
#   * the configuration is not the host name the record was taken on,
#     which is what test_suite.py falls back to without --machine_name
#   * an in situ record does not name its host (machine_info.node)
#   * the timestamp is not in the future
#
# Per-site baseline directories must carry public names as well.
#
# With --base, a pull request that adds history files adds nothing else
# (James, 8 Dec 2026): records go in a records-only pull request, which needs
# no code review; code and docs go in their own, small enough for CodeRabbit.
#
# Every configuration with results has a complete entry in
# Testing/machines.json (Testing/machines.py, REQUIRED): what the machine is
# is a mandatory part of a submission. A new record whose machine_info
# disagrees with its entry (another CPU count or GPU) is printed as a note,
# not a failure: it is either a run on another node kind or a description to
# update, and a person decides which.
#
# Every vignette directory has a complete entry in vignettes.json, the
# catalogue the site's "Find a vignette" page searches (Testing/catalogue.py,
# REQUIRED; #171).
#
#   python3 Testing/check_submission.py                       all files
#   python3 Testing/check_submission.py --base origin/master  and new records
#
# Exit 0 when everything passes, 1 with one line per problem otherwise.
# Standard library only.
#
# Author: James Kress, <james@jameskress.com>

import argparse
import datetime
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalogue  # noqa: E402
from dashboard import (  # noqa: E402
    PUBLIC_NAMES,
    REPO_ROOT,
    SUITES,
    VIGNETTE_RE,
    public_name,
)
from metrics import MIN_COMPARABLE_SCHEMA  # noqa: E402
import machines  # noqa: E402

PREFIX = "performance_metrics_"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?$")
IMAGE = re.compile(r"\.(png|jpe?g)$", re.IGNORECASE)


def valid_timestamp(text):
    """The record key's shape, and a real date and time (no 30 February)."""
    return parse_timestamp(text) is not None


def parse_timestamp(text):
    """The record key as a datetime, or None. Any number of fraction digits:
    Python before 3.11 parses only 3 or 6, so the fraction is padded to 6."""
    if not TIMESTAMP.match(text):
        return None
    whole, _, fraction = text.partition(".")
    if fraction:
        whole += "." + (fraction + "000000")[:6]
    try:
        return datetime.datetime.fromisoformat(whole)
    except ValueError:
        return None


def name_problem(name):
    """Why `name` cannot be published as a configuration, or None."""
    if not NAME.match(name):
        return "use only letters, digits, '.', '_' and '-'"
    try:
        public_name(name)
    except SystemExit as exc:
        return str(exc)
    return None


def history_files(repo):
    """Every history file in the tree, wherever it is, relative to `repo`.

    The whole tree, not just the vignettes' Testing/ directories: a file
    committed anywhere else is read by nothing, so it is a problem to report,
    not one to miss. Hidden directories and build output are skipped.
    """
    found = []
    for directory, subdirs, files in os.walk(repo):
        subdirs[:] = [
            d for d in subdirs if not d.startswith((".", "_site")) and d != "output"
        ]
        for name in files:
            if name.startswith(PREFIX) and name.endswith(".json"):
                found.append(os.path.relpath(os.path.join(directory, name), repo))
    return sorted(found)


def base_document(repo, base, path):
    """The file's JSON object at `base`; {} when it did not exist there."""
    try:
        text = subprocess.run(
            ["git", "-C", repo, "show", "{0}:{1}".format(base, path)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except subprocess.CalledProcessError:
        return {}
    try:
        document = json.loads(text)
    except ValueError:
        return {}
    return document if isinstance(document, dict) else {}


# An absolute or home path anywhere in a string: /home/me/x, --file=~/x,
# -L/home/me/lib, --prefix/home/me, file:///home/me, //home/me, ~me/x,
# $HOME/x, C:\Users\me, \\server\share. "MB/s", "and/or" and "https://..."
# are not. After a character that ends a word, as in "(Blackwell)/PCIe/SSE2",
# or an option's name, only under a directory that such paths start with.
_HOME = r"\$\{?[A-Za-z_]\w*\}?|~(?:[A-Za-z][\w.-]*)?"
_ROOT = (
    r"/(?:home|[Uu]sers?|root|private|p?scratch\w*|projects?|work|data|lustre|gpfs|"
    r"nfs|beegfs|afs|cvmfs|vast|nobackup|storage|export|cluster|global|Volumes|"
    r"ibex|apps?|sw|software|opt|usr|var|tmp|mnt|media|srv|etc)\d*"
)
_WINDOWS = r"[A-Za-z]:[\\/]|\\\\\w"
_OPENS = r"(?:^|[\s=:,;|@`'\"(\[{<>])"
PRIVATE_PATH = re.compile(
    r"(?:{opens}(?:--?[A-Za-z])?|file://|(?:^|[\s='\"(,;])/)"
    r"(?:(?:{home}|/[^\s/:,'\"=]+)/|{windows})[^\s]"
    r"|(?:[)\]}}%!?#*+&-]|{opens}--?[A-Za-z][A-Za-z0-9-]{{0,40}})"
    r"(?:(?:{home}|{root})/|{windows})[^\s]".format(
        opens=_OPENS, home=_HOME, root=_ROOT, windows=_WINDOWS
    )
)


def private_paths(value, where=""):
    """The fields of a record that hold a path. A path can name a user or a
    private install, and the record is published."""
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    else:
        found = isinstance(value, str) and PRIVATE_PATH.search(value)
        return [where] if found else []
    found = []
    for key, item in items:
        if isinstance(key, str) and PRIVATE_PATH.search(key):
            # Not named: this message can end up in a public log.
            found.append("a key in {0}".format(where or "the record"))
            key = "<...>"
        found += private_paths(item, "{0}.{1}".format(where, key).lstrip("."))
    return found


def insitu_record(record):
    build = record.get("build")
    return isinstance(build, dict) and build.get("tool") == "insitu"


def check_new_record(config, timestamp, record, now):
    problems = [
        "{0} holds a file path, which would be published".format(field)
        for field in private_paths(record)
    ]
    schema = record.get("metrics_schema")
    if not isinstance(schema, int) or schema < MIN_COMPARABLE_SCHEMA:
        problems.append(
            "metrics_schema {0!r}: record with the current test_suite.py "
            "(schema {1} or newer)".format(schema, MIN_COMPARABLE_SCHEMA)
        )
    if not isinstance(record.get("run_id"), str) or not record["run_id"]:
        problems.append("no run_id: record with the current test_suite.py")
    elapsed = record.get("execution_time")
    if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)):
        problems.append("execution_time is not a number")
    if not isinstance(record.get("run_succeeded"), bool):
        problems.append("run_succeeded is not true or false")
    node = str((record.get("machine_info") or {}).get("node") or "")
    # A host listed in PUBLIC_NAMES is published under its public name.
    hosts = {node.lower(), node.split(".", 1)[0].lower()}
    if node and config not in PUBLIC_NAMES and config.lower() in hosts:
        problems.append(
            "the configuration is the host name '{0}': pass --machine_name "
            "with a public name".format(node)
        )
    elif node and config not in PUBLIC_NAMES and insitu_record(record):
        # test_suite.py leaves it out of these.
        problems.append("machine_info.node holds a host name: set it to null")
    when = parse_timestamp(timestamp)
    if when is not None and when > now + datetime.timedelta(days=1):
        problems.append("timestamp is in the future")
    return problems


def machine_problems(repo, configs):
    """Configurations with results but no complete machines.json entry, and
    entries that are incomplete whether or not they have results."""
    try:
        described = machines.load(repo)
    except ValueError as exc:
        return ["{0}: does not parse: {1}".format(machines.MACHINES_FILE, exc)]
    retired = set()
    try:
        with open(
            os.path.join(repo, "Testing", "retired_configurations.json")
        ) as handle:
            retired = {k for k in json.load(handle) if not k.startswith("_")}
    except (OSError, ValueError):
        pass
    problems = []
    for config in sorted(configs):
        if config not in described:
            problems.append(
                "{0}: configuration '{1}' has results but no entry: describe the "
                "machine (Testing/ADD_YOUR_SITE.md, 'Describe your machine')".format(
                    machines.MACHINES_FILE, config
                )
            )
    for config, entry in sorted(described.items()):
        for problem in machines.entry_problems(config, entry, config in retired):
            problems.append("{0}: {1}".format(machines.MACHINES_FILE, problem))
    return problems


def machine_notes(repo, path, base):
    """Notes for new records whose machine_info disagrees with the entry."""
    config = os.path.basename(path)[len(PREFIX) : -len(".json")]
    try:
        entry = machines.load(repo).get(config)
        with open(os.path.join(repo, path), encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError):
        return []
    # A malformed entry is machine_problems' failure to report; it must not
    # crash the notes before that failure is printed.
    if not isinstance(entry, dict) or not isinstance(document, dict):
        return []
    old = base_document(repo, base, path) or {}
    notes = []
    for timestamp, record in document.items():
        if timestamp in old or not isinstance(record, dict):
            continue
        for note in machines.record_mismatches(
            config, entry, record.get("machine_info")
        ):
            if note not in notes:
                notes.append(note)
    return notes


INSITU_SUITE = "In_Situ_Vignettes"
INSITU_RE = re.compile(r"^gs\d+_")  # test_suite.INSITU_DIR_RE


def check_file(repo, path, base=None, now=None):
    """[problem, ...] for one history file, each prefixed with where."""
    now = now or datetime.datetime.now()
    parts = path.split(os.sep)
    vignette = parts[-3] if len(parts) >= 4 else ""
    config = os.path.basename(path)[len(PREFIX) : -len(".json")]
    problems = []
    suites = {suite for _tool, suite in SUITES}
    # The in situ suite (#184) records its runs too; the dashboard reads them
    # once #189 adds its pages, and the records must be kept until then.
    insitu = (
        len(parts) == 4
        and parts[0] == INSITU_SUITE
        and parts[2] == "Testing"
        and INSITU_RE.match(vignette)
    )
    if not insitu and (
        len(parts) != 4
        or parts[0] not in suites
        or parts[2] != "Testing"
        or not VIGNETTE_RE.match(vignette)
    ):
        problems.append(
            "not in a vignette's Testing/ directory "
            "(<suite>/<vignette>/Testing/), so nothing reads it"
        )
    reason = name_problem(config)
    if reason:
        problems.append("configuration name '{0}': {1}".format(config, reason))
    try:
        with open(os.path.join(repo, path), encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError) as exc:
        problems.append("does not parse: {0}".format(exc))
        return ["{0}: {1}".format(path, p) for p in problems]
    if not isinstance(document, dict):  # null, a list, a number...
        problems.append("not a JSON object of timestamped records")
        return ["{0}: {1}".format(path, p) for p in problems]
    old = base_document(repo, base, path) if base else None
    for timestamp, record in document.items():
        where = "{0} [{1}]".format(path, timestamp)
        if not valid_timestamp(timestamp):
            problems.append("{0}: key is not an ISO-8601 timestamp".format(where))
        if not isinstance(record, dict):
            problems.append("{0}: record is not an object".format(where))
            continue
        if record.get("test_name") != vignette:
            problems.append(
                "{0}: test_name {1!r} is not {2!r}".format(
                    where, record.get("test_name"), vignette
                )
            )
        if old is not None and timestamp not in old:
            for problem in check_new_record(config, timestamp, record, now):
                problems.append("{0}: {1}".format(where, problem))
    return [p if p.startswith(path) else "{0}: {1}".format(path, p) for p in problems]


def baseline_problems(repo):
    """Per-site baseline directories whose names cannot be published."""
    problems = []
    for suite in [suite for _tool, suite in SUITES] + [INSITU_SUITE]:
        pattern = os.path.join(repo, suite, "*", "Testing", "Baseline", "*")
        for directory in sorted(glob.glob(pattern)):
            if not os.path.isdir(directory):
                continue
            if not any(IMAGE.search(f) for f in os.listdir(directory)):
                continue
            reason = name_problem(os.path.basename(directory))
            if reason:
                problems.append(
                    "{0}: baseline directory name: {1}".format(
                        os.path.relpath(directory, repo), reason
                    )
                )
    return problems


def is_history_file(path):
    """A <suite>/<vignette>/Testing/performance_metrics_<config>.json path."""
    parts = path.replace("\\", "/").split("/")
    return (
        len(parts) >= 3
        and parts[-2] == "Testing"
        and parts[-1].startswith(PREFIX)
        and parts[-1].endswith(".json")
    )


def changed_paths(repo, base):
    """The paths this branch changes against `base` (its merge base), or
    None when git cannot tell (no repository, or an unknown base)."""
    try:
        out = subprocess.run(
            # --no-renames: a renamed history file must count at both its
            # old and its new path, or a rename plus an edit elsewhere
            # would pass as a change with no records.
            [
                "git",
                "-C",
                repo,
                "diff",
                "--no-renames",
                "--name-only",
                # -z: NUL-separated and never quoted. Without it git writes a
                # non-ASCII path as "caf\303\251.md", which is no path.
                "-z",
                "{0}...HEAD".format(base),
            ],
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [
        path
        for path in out.decode("utf-8", errors="surrogateescape").split("\0")
        if path
    ]


def mixed_change_problems(paths, base=None):
    """Records and anything else in one pull request: refused.

    paths None means git could not compare against `base`: that is a
    problem in itself, not an empty change (an unknown --base must not
    let a mixed branch pass)."""
    if paths is None:
        return [
            "cannot list this branch's changes against {0}: the records-only "
            "check did not run (is the base fetched?)".format(base or "the base")
        ]
    if not paths:
        return []
    records = [p for p in paths if is_history_file(p)]
    others = [p for p in paths if not is_history_file(p)]
    if not records or not others:
        return []
    shown = ", ".join(others[:5]) + (" ..." if len(others) > 5 else "")
    return [
        "this pull request changes {0} history file(s) and {1} other file(s) "
        "({2}): records go in a records-only pull request, everything else in "
        "its own (AGENTS.md, Records-only pull requests)".format(
            len(records), len(others), shown
        )
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check the history files and baselines a pull request adds."
    )
    parser.add_argument("--repo", default=REPO_ROOT, help="Repository root.")
    parser.add_argument(
        "--base",
        help="Git revision to compare against; records not in it get the "
        "new-record checks (a pull request's base, e.g. origin/master).",
    )
    args = parser.parse_args(argv)
    problems = []
    files = list(history_files(args.repo))
    for path in files:
        problems.extend(check_file(args.repo, path, args.base))
    problems.extend(baseline_problems(args.repo))
    configs = {os.path.basename(p)[len(PREFIX) : -len(".json")] for p in files}
    problems.extend(machine_problems(args.repo, configs))
    problems.extend(catalogue.problems(args.repo))
    if args.base:
        problems.extend(
            mixed_change_problems(changed_paths(args.repo, args.base), args.base)
        )
    notes = []
    if args.base:
        for path in files:
            for note in machine_notes(args.repo, path, args.base):
                if note not in notes:
                    notes.append(note)
    for problem in problems:
        print(problem)
    for note in notes:
        print("note: " + note, file=sys.stderr)
    print(
        "{0} history files checked{1}: {2}".format(
            len(files),
            " against {0}".format(args.base) if args.base else "",
            "{0} problem(s)".format(len(problems)) if problems else "all pass",
        ),
        file=sys.stderr,
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
