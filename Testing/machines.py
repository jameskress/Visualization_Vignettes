#!/usr/bin/env python3
#
# Visualization Vignettes
#
# machines.py -- what each configuration's machine is (Testing/machines.json)
#
# A configuration name (ibex-egl-a100, shaheen3-ppn) says where results came
# from, not what the machine was. Two configurations time differently for
# reasons a reader cannot see from the name: the CPU, the GPU, whether the job
# had the node to itself, software or GPU rendering. machines.json says it,
# one entry per configuration, and every field below is mandatory: the
# dashboard shows the entries on its Machines page and at the top of each
# configuration page, and check_submission.py refuses results of a
# configuration with no complete entry (28 Nov 2026, James: "a mandatory
# section").
#
# Standard library only, and no import of paraview or visit.
#
# Author: James Kress, <james@jameskress.com>

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
MACHINES_FILE = os.path.join("Testing", "machines.json")

# field: (what it means, as ADD_YOUR_SITE.md says it). Order is the order the
# dashboard shows them in.
REQUIRED = (
    (
        "site",
        "the site group the dashboard files it under: Workstation, Ibex, Shaheen or Other",
    ),
    ("system", "the machine or cluster, in words"),
    ("partition", "the Slurm partition, or 'none (no scheduler)'"),
    ("summary", "one sentence: what this configuration is and why it is in the suite"),
    (
        "node_selection",
        "the exact options that pick the node kind (constraint, nodelist, gres)",
    ),
    ("cpu", "CPU model, sockets and cores"),
    ("logical_cpus", "logical CPUs on the node (a number)"),
    ("smt", "whether simultaneous multithreading is on (true or false)"),
    ("memory_gb", "node memory in GB (a number)"),
    ("gpu", "GPU model and count, or 'none'"),
    (
        "rendering",
        "how each tool renders: EGL on the GPU, GLX, Mesa (software), OSPRay",
    ),
    ("os", "operating system and version"),
    ("scheduler", "Slurm, PBS, ..., or 'none'"),
    ("launcher", "how MPI ranks start: srun, mpirun, mpiexec"),
    ("whole_node", "whether the job has the node to itself, and if not, what it holds"),
    ("energy", "the energy sources recorded (a list; empty when none)"),
    ("tools", "the tools this configuration runs: ParaView, VisIt"),
    ("batch_script", "the script that runs the suite there"),
)
REQUIRED_KEYS = tuple(key for key, _ in REQUIRED)
OPTIONAL = (
    ("interconnect", "the network between nodes, when it matters"),
    ("notes", "anything a reader comparing times should know"),
)
SITES = ("Workstation", "Ibex", "Shaheen", "Other")
TOOLS = ("ParaView", "VisIt")
NUMBERS = ("logical_cpus", "memory_gb")


def load(repo_root=None):
    """{configuration: entry}, without the "_about" note. {} when the file
    is missing; a file that does not parse raises, since a broken file must
    not read as "no machines described"."""
    path = os.path.join(repo_root or os.path.dirname(HERE), MACHINES_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except FileNotFoundError:
        return {}
    if not isinstance(document, dict):
        raise ValueError("{0} is not a JSON object".format(MACHINES_FILE))
    return {k: v for k, v in document.items() if not k.startswith("_")}


def entry_problems(config, entry, retired=False):
    """[problem, ...] for one configuration's entry. A retired
    configuration may give null for the numbers its old records never held."""
    if not isinstance(entry, dict):
        return ["{0}: entry is not an object".format(config)]
    problems = []
    for key in REQUIRED_KEYS:
        if key not in entry:
            problems.append("{0}: missing '{1}'".format(config, key))
            continue
        value = entry[key]
        if key in NUMBERS:
            if value is None and retired:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                problems.append("{0}: '{1}' is not a number".format(config, key))
        elif key == "smt":
            if not isinstance(value, bool):
                problems.append("{0}: 'smt' is not true or false".format(config))
        elif key in ("energy", "tools"):
            if not isinstance(value, list) or not all(
                isinstance(v, str) and v.strip() for v in value
            ):
                problems.append("{0}: '{1}' is not a list of names".format(config, key))
            elif key == "tools" and (not value or set(value) - set(TOOLS)):
                problems.append(
                    "{0}: 'tools' must name {1}".format(config, " and/or ".join(TOOLS))
                )
        elif not isinstance(value, str) or not value.strip():
            problems.append("{0}: '{1}' is empty".format(config, key))
    if entry.get("site") not in SITES:
        problems.append(
            "{0}: 'site' is {1!r}, not one of {2}".format(
                config, entry.get("site"), ", ".join(SITES)
            )
        )
    return problems


def gpu_names(entry):
    """Lower-cased words of the entry's GPU text, for a loose match."""
    return str(entry.get("gpu", "")).lower()


def record_mismatches(config, entry, machine_info):
    """Notes (not failures) where a record's machine_info disagrees with the
    description: a run on another node kind, or a description gone stale."""
    notes = []
    info = machine_info or {}
    cpus = info.get("logical_cpus")
    if (
        isinstance(cpus, int)
        and isinstance(entry.get("logical_cpus"), int)
        and cpus != entry["logical_cpus"]
    ):
        notes.append(
            "{0}: the record ran on {1} logical CPUs, the description says {2}".format(
                config, cpus, entry["logical_cpus"]
            )
        )
    gpus = info.get("gpus") or []
    described = gpu_names(entry)
    for gpu in gpus:
        name = str(gpu.get("name", "")).lower()
        # "NVIDIA A100-SXM4-80GB" matches "1 x NVIDIA A100-SXM4-80GB";
        # compare on the model token after the vendor words.
        model = [
            w
            for w in name.replace("-", " ").split()
            if w not in ("nvidia", "tesla", "geforce", "quadro")
        ]
        if model and model[0] not in described.replace("-", " "):
            notes.append(
                "{0}: the record ran on a {1}, the description says '{2}'".format(
                    config, gpu.get("name"), entry.get("gpu")
                )
            )
            break
    if gpus and described.startswith("none"):
        notes.append(
            "{0}: the record saw GPUs, the description says none".format(config)
        )
    return notes
