#!/usr/bin/env python3
"""Catalog every attempt of every Gray-Scott sweep run, with its software
stack, its launch layout and whether its numbers are still valid.

Usage:
    run_catalog.py --registry REGISTRY.json --db catalog.sqlite \
        [--csv catalog.csv] [--topology FILE] <runs_dir> [<runs_dir> ...]
    run_catalog.py --db catalog.sqlite --query valid-current
    run_catalog.py --db catalog.sqlite --sql "select ..."

Why: a sweep that runs for weeks changes under its own feet. The Paper 2
sweep (Nov-Dec 2026) changed ADIOS2 four times, Ascent and Conduit through
symlinks that kept their paths, ParaView for some runs only, the CPU layout
twice and the telemetry sampler once, and each rerun moved the previous
results into a subdirectory of the run (layout-B/, pre-adios52de/, ...).
PROVENANCE.txt says all of it in prose. This makes it a table.

What one row is: an ATTEMPT, one set of results of one run id. The current
results sit at the top of the run directory (slot ""), and every set-aside
subdirectory that holds results is an earlier attempt (slot "layout-B",
"pre-adios52de", "layout-B/failed-preflight" ...). Files of an attempt in a
slot are named as at the top: <slot>/<id>_metadata.json, <slot>/settings.json,
<slot>/telemetry/<job>/ldd.txt.

For each attempt it records

* identity: run id, slot, job id(s), start time, exit status (only an
  explicit "Run exit status: 0" is success; no line is "no_status");
* configuration: the corpus_index.py columns (nodes, backends, grid ...);
* the software STACK: each component (gray-scott build, ADIOS2, ParaView,
  the ParaView that Catalyst loads, Ascent, Conduit, MPI, libfabric, Darshan)
  and its variant, resolved from the job's own ldd capture, the job script
  and the settings, and the registry's timeline for paths whose target
  changed in place (a symlink swapped mid-sweep keeps its path in ldd);
  stack_id is a hash of the resolved components;
* the LAYOUT: the simulation srun's CPUs per task, job-wide CPU flags, the
  inline Catalyst thread settings, the telemetry sampler variant, and, where
  a run has them, fixed addresses, a staged Catalyst and --counters;
  layout_id hashes them;
* VALIDITY: every registry issue whose condition matches (for example "CCE
  Ascent", "layout A at 256+ nodes"), whether the attempt was superseded
  (any slot but the top) and the registry's reason for the set-aside.

The registry (JSON, one per sweep, kept beside the sweep, not in git: it
names paths and nodes) holds the timeline of in-place swaps, the variant of
each known library directory, set-aside reasons, named stacks and issues;
run_catalog.py --help-registry prints its format. Anything the registry does
not know is recorded as found (the directory itself) and listed in the
unregistered table, so a new build cannot slip in unnoticed.

Python 3.6 and the standard library only, like the rest of these scripts:
it runs on a Shaheen login node next to the runs.
"""
import argparse
import csv
import datetime
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import corpus_index  # noqa: E402

SCHEMA = 1

# Subdirectories of a run that are part of an attempt, not earlier attempts.
NOT_A_SLOT = re.compile(
    r"^(data|telemetry|perf|catalyst_timers|reader_timers|ascent_timers)"
    r"($|\.before)|_darshan$|^core"
)

# corpus_index columns that come from the telemetry exports of one job.
TELEMETRY_COLUMNS = (
    "energy_j",
    "node_power_mean_w",
    "nodes_sampled",
    "nodes_expected",
    "nodes_ended_early",
    "sample_gap_max_s",
    "nic_tx_bytes",
    "nic_rx_bytes",
)
TELEMETRY_PREFIXES = (
    "darshan_",
    "placement_",
    "platform_nodes_",
    "platform_variants",
    "platform_nic_fw",
    "platform_max_load",
)

# Library file -> component. The first match wins; the variant is then the
# registry's name for the library's directory at the attempt's time.
COMPONENT_LIBS = (
    ("adios2", re.compile(r"^libadios2_core(_mpi)?\.so")),
    ("paraview", re.compile(r"^libvtkCommonCore-pv[\d.]+\.so")),
    ("ascent", re.compile(r"^libascent_mpi\.so")),
    ("conduit", re.compile(r"^libconduit\.so")),
    ("mpich", re.compile(r"^libmpi_(gnu|cray)\w*\.so")),
    ("libfabric", re.compile(r"^libfabric\.so")),
)

REGISTRY_HELP = """Registry format (JSON):
{
  "schema": 1,
  "utc_offset": "+03:00",            # local time of the times below and of job.txt
  "libdirs": {                        # library directory (as ldd prints it) -> variant
    "<dir>": "adios2-52de5a205-noarena",
    "<dir behind a swapped symlink>": [
      {"until": "2026-11-29T06:23", "variant": "ascent-0.9.6-meshindex-cce"},
      {"variant": "ascent-0.9.6-meshindex-gnu"}         # no "until": from then on
    ]
  },
  "bindirs": {"<install dir of gray-scott>": "gs-4288f89-td3"},   # same timeline form allowed
  "catalyst": {"<catalyst_lib_path>": "pv-6.2.1-stock"},
  "darshan": {"<libdarshan.so path>": "darshan-3.4.7"},
  "sampler": {"<node_sampler.sh path>": [{"until": "...", "variant": "forking"}, {"variant": "fork-free"}]},
  "slots": {"layout-B": "rerun on the #214 settings (S6 ...)", "failed-*": "failed attempt, rerun"},
  "stacks": [{"name": "transit-noarena-td3", "match": {"adios2": "adios2-52de5a205-noarena", "gray-scott": "gs-*-td3"}}],
  "issues": [
    {"id": "cce-ascent", "effect": "invalid",            # invalid | biased | note
     "note": "Ascent built by CCE: in transit render 6.3x, inline 1.5x slower per step",
     "when": {"component.ascent": ["ascent-0.9.6-meshindex-cce"], "id": "ascent"}}
  ]
}
"when" keys (all must hold; values: a list = any of, a string = glob for
component/layout/settings keys and a regex for "id"):
  component.<name>   layout.<key>   settings.<key>   id (regex on the run id)
  slot (glob)   sim_nodes_min / sim_nodes_max (ints)   nodes (any of these hosts ran it)
  start_before / start_after (local times)
"""


# ---------------------------------------------------------------- helpers


def _read(path):
    try:
        with open(path, errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def _load_json(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _parse_local(text, offset):
    """'2026-11-29T06:23[:SS]' in the registry's local time -> aware UTC."""
    if not text:
        return None
    text = text.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            naive = datetime.datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    else:
        return None
    return (naive - offset).replace(tzinfo=datetime.timezone.utc)


def _offset(text):
    m = re.match(r"^([+-])(\d\d):(\d\d)$", text or "+00:00")
    if not m:
        raise ValueError("utc_offset must look like +03:00")
    delta = datetime.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return delta if m.group(1) == "+" else -delta


def _glob_match(value, pattern):
    import fnmatch

    return value is not None and fnmatch.fnmatchcase(str(value), str(pattern))


def _short_hash(obj):
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# --------------------------------------------------------------- registry


class Registry(object):
    def __init__(self, data):
        self.data = data or {}
        self.offset = _offset(self.data.get("utc_offset", "+00:00"))
        self.unregistered = {}  # (kind, key) -> count

    def _timeline(self, entry, when):
        """A variant, or the variant in force at `when` (aware UTC) from a
        list of {"until": local time, "variant": ...}; the last entry has no
        "until". An unknown time on a timeline is unknown, not the latest."""
        if isinstance(entry, str):
            return entry
        if not isinstance(entry, list) or not all(
            isinstance(step, dict) and "variant" in step for step in entry
        ):
            raise ValueError(
                "registry entry must be a string or a list of"
                ' {"until": ..., "variant": ...}: %r' % (entry,)
            )
        if when is None:
            return "unknown-time"
        for step in entry:
            until = _parse_local(step.get("until"), self.offset)
            if until is None or when < until:
                return step["variant"]
        return entry[-1]["variant"]

    def lookup(self, kind, key, when, default=None):
        """Variant of `key` in registry section `kind` ("libdirs" ...).
        The longest registered prefix wins, so one entry can name a whole
        install tree."""
        table = self.data.get(kind) or {}
        best = None
        for prefix in table:
            if key == prefix or key.startswith(prefix.rstrip("/") + "/"):
                if best is None or len(prefix) > len(best):
                    best = prefix
        if best is None:
            if key:
                self.unregistered[(kind, key)] = (
                    self.unregistered.get((kind, key), 0) + 1
                )
            return default if default is not None else key
        return self._timeline(table[best], when)

    def slot_reason(self, slot):
        if not slot:
            return None
        last = slot.split("/")[-1]
        for pattern, reason in (self.data.get("slots") or {}).items():
            if _glob_match(last, pattern):
                return reason
        return None

    def stack_name(self, components):
        for stack in self.data.get("stacks") or []:
            if all(
                _glob_match(components.get(k), v)
                for k, v in stack.get("match", {}).items()
            ):
                return stack["name"]
        return None

    def issues(self, row, components, layout, settings, nodes, when):
        hits = []
        for issue in self.data.get("issues") or []:
            if self._holds(
                issue.get("when") or {}, row, components, layout, settings, nodes, when
            ):
                hits.append(issue)
        return hits

    def _holds(self, cond, row, components, layout, settings, nodes, when):
        for key, want in cond.items():
            if key.startswith("component."):
                have = components.get(key.split(".", 1)[1])
            elif key.startswith("layout."):
                have = layout.get(key.split(".", 1)[1])
            elif key.startswith("settings."):
                have = settings.get(key.split(".", 1)[1])
            elif key == "id":
                wants = want if isinstance(want, list) else [want]
                if not any(re.search(w, row["id"]) for w in wants):
                    return False
                continue
            elif key == "slot":
                have = row["slot"]
            elif key == "sim_nodes_min":
                if row.get("sim_nodes") is None or row["sim_nodes"] < want:
                    return False
                continue
            elif key == "sim_nodes_max":
                if row.get("sim_nodes") is None or row["sim_nodes"] > want:
                    return False
                continue
            elif key == "nodes":
                wants = want if isinstance(want, list) else [want]
                if not (set(wants) & set(nodes or ())):
                    return False
                continue
            elif key in ("start_before", "start_after"):
                limit = _parse_local(want, self.offset)
                if when is None or limit is None:
                    return False
                if key == "start_before" and not when < limit:
                    return False
                if key == "start_after" and not when >= limit:
                    return False
                continue
            else:
                raise ValueError("unknown issue condition " + key)
            wants = want if isinstance(want, list) else [want]
            if not any(_glob_match(have, w) for w in wants):
                return False
        return True


# ------------------------------------------------------------ discovery


def find_attempts(runs_dir):
    """(run_id, slot, slot_dir) for every attempt under a runs directory."""
    out = []
    # An unreadable root or subdirectory stops the build (OSError) rather
    # than publishing a catalog that silently lacks its attempts: the
    # previous catalog stays in place (write_db replaces it only at the end).
    names = sorted(os.listdir(runs_dir))
    for name in names:
        run_dir = os.path.join(runs_dir, name)
        if not os.path.isdir(run_dir) or name.endswith("_darshan"):
            continue
        out.append((name, "", runs_dir, run_dir))
        out.extend(_slots(name, run_dir, ""))
    return out


def _slots(run_id, directory, parent, depth=0):
    found = []
    if depth > 3:
        return found
    names = sorted(os.listdir(directory))
    for name in names:
        path = os.path.join(directory, name)
        if not os.path.isdir(path) or NOT_A_SLOT.search(name):
            continue
        slot = parent + "/" + name if parent else name
        if _has_results(run_id, path):
            found.append((run_id, slot, path, path))
        found.extend(_slots(run_id, path, slot, depth + 1))
    return found


def _has_results(run_id, path):
    return bool(
        glob.glob(os.path.join(path, "slurm-*.out"))
        or os.path.exists(os.path.join(path, run_id + "_metadata.json"))
        or os.path.isdir(os.path.join(path, "telemetry"))
        or os.path.exists(os.path.join(path, run_id + "_job.sbat"))
    )


# ------------------------------------------------------------- one attempt


def _job_outputs(run_dir):
    """{job_id: exit status or None} from the job's slurm-<job>.out files."""
    jobs = {}
    for path in glob.glob(os.path.join(run_dir, "slurm-*.out")):
        m = re.search(r"slurm-(\d+)\.out$", path)
        if not m:
            continue
        text = _read(path) or ""
        statuses = re.findall(r"^Run exit status: (-?\d+)", text, re.M)
        jobs[m.group(1)] = int(statuses[-1]) if statuses else None
    return jobs


def _script(prefix, run_dir):
    """The job script that ran: <id>_job.sbat (copied by the job itself),
    else the generator's copy a rerun set aside (generated-script-*.sbat)."""
    for path in [prefix + "_job.sbat"] + sorted(
        glob.glob(os.path.join(run_dir, "generated-script*.sbat"))
    ):
        text = _read(path)
        if text:
            return path, text
    return "", ""


def _layout(script, settings):
    """Launch settings that change timings without changing the software."""
    lay = {}
    jobwide = re.search(r"^#SBATCH --cpus-per-task=(\d+)", script, re.M)
    lay["jobwide_cpus_per_task"] = jobwide.group(1) if jobwide else "none"
    lay["jobwide_nomultithread"] = (
        "yes" if re.search(r"^#SBATCH --hint=nomultithread", script, re.M) else "no"
    )
    # The simulation's srun: the one that launches $EXE_SIM (possibly
    # through a wrapper). Its options are the lines before it.
    sim = re.search(r"^srun [^\n]*(?:\\\n[^\n]*)*?\$EXE_SIM", script, re.M)
    block = sim.group(0) if sim else ""
    cpt = re.search(r"--cpus-per-task=(\d+)", block)
    lay["sim_cpus_per_task"] = cpt.group(1) if cpt else ("none" if block else "unknown")
    lay["sim_hint"] = "nomultithread" if "--hint=nomultithread" in block else "none"
    lay["inline_catalyst_env"] = (
        "unbound" if re.search(r"^export OMP_PROC_BIND=false", script, re.M) else "none"
    )
    lay["telemetry"] = "yes" if "node_sampler" in script else "no"
    sampler = re.search(r"(\S*node_sampler[\w-]*\.sh)", script)
    lay["sampler_path"] = sampler.group(1) if sampler else ""
    wrap = re.search(r"^\s*(\S*perfwrap\S*)\s", script, re.M)
    lay["rank_wrapper"] = os.path.basename(wrap.group(1)) if wrap else "none"
    lay["mode"] = (
        "transit"
        if "$EXE_STAGE" in script
        and re.search(r"^srun [^\n]*(?:\\\n[^\n]*)*?\$EXE_STAGE", script, re.M)
        else ("inline" if block else "unknown")
    )
    lay["overwrite_last_step"] = str(settings.get("overwrite_last_step"))
    # Only when on: a key for every run would change all earlier layout_ids.
    if settings.get("fixed_addresses"):
        lay["fixed_addresses"] = "yes"
    stage = settings.get("catalyst_stage")
    if isinstance(stage, dict) and stage.get("enabled"):
        lay["catalyst_staged"] = "yes"
    if settings.get("counters"):  # perf stat around each rank, and DXT
        lay["counters"] = "yes"
    return lay


def _ldd(path):
    """{program path: {library file: resolved path}} from an ldd capture."""
    text = _read(path)
    if not text:
        return None
    progs, current = {}, None
    for line in text.splitlines():
        if line.startswith("== "):
            current = line[3:].strip()
            progs[current] = {}
        elif "=>" in line and current is not None:
            name, rest = line.strip().split("=>", 1)
            target = rest.strip().split(" (")[0].strip()
            # RPATHs such as lib64/../lib64 print as written; normalise so one
            # directory has one name.
            if target.startswith("/"):
                target = os.path.normpath(target)
            progs[current][name.strip()] = target
    return progs


def _job_key(job):
    """Sort key for Slurm job ids, het (123+0) and array (123_4) ones too."""
    parts = re.findall(r"\d+", str(job))
    return tuple(int(x) for x in parts) or (-1,), str(job)


def _start_time(meta, run_dir, job, offset, job_txt=None):
    """Aware UTC start time of the attempt's own job: the simulation's
    record when it belongs to that job, else that job's Slurm StartTime,
    else its PHASE job_start line. Never another job's (CodeRabbit on
    #258: a leftover telemetry/<old job>/job.txt must not date the attempt)."""
    text = (meta or {}).get("start_time_utc")
    if text and str(meta.get("slurm_job_id") or job) == job:
        try:
            return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc
            )
        except ValueError:
            pass
    if not job:
        return None
    jt = job_txt
    if jt is None:
        jt = _read(os.path.join(run_dir, "telemetry", job, "job.txt")) or ""
    m = re.search(r"\bStartTime=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", jt)
    if m:
        local = datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")
        return (local - offset).replace(tzinfo=datetime.timezone.utc)
    out = os.path.join(run_dir, "slurm-%s.out" % job)
    m = re.search(r"^PHASE job_start (\d+)", _read(out) or "", re.M)
    if m:
        return datetime.datetime.fromtimestamp(int(m.group(1)), datetime.timezone.utc)
    return None


def index_attempt(reg, run_id, slot, results_dir, run_dir, topology=None):
    prefix = os.path.join(results_dir, run_id)
    row = corpus_index.index_run(results_dir, run_id, topology, run_dir=run_dir)
    row["slot"] = slot
    row["attempt_id"] = run_id + ("@" + slot if slot else "")
    row["run_dir"] = run_dir

    outputs = _job_outputs(run_dir)
    tel_jobs = [
        os.path.basename(p)
        for p in glob.glob(os.path.join(run_dir, "telemetry", "*"))
        if os.path.basename(p).isdigit()
    ]
    meta = _load_json(prefix + "_metadata.json") or {}
    job_ids = set(outputs) | set(tel_jobs)
    if meta.get("slurm_job_id"):
        job_ids.add(str(meta["slurm_job_id"]))
    # The attempt's job: the one the simulation recorded, else the job that
    # took the run directory (run_job.txt, written before the run), else the
    # newest. Never the telemetry exports' job: a rerun without telemetry
    # leaves an earlier job's exports beside its results (CodeRabbit on #258).
    owner = (_read(os.path.join(run_dir, "run_job.txt")) or "").strip()
    if owner:
        job_ids.add(owner)
    primary = str(meta.get("slurm_job_id") or owner or "") or (
        max(job_ids, key=_job_key) if job_ids else ""
    )
    # corpus_index imported the telemetry exports (energy, NIC, Darshan,
    # platform, placement) of the job its _telemetry.json or _tel_job.txt
    # names; a rerun without telemetry leaves an earlier job's exports. When
    # that job is not this attempt's, those figures are left unknown
    # (CodeRabbit on #258).
    tel_job = row.get("job_id")
    row["telemetry_job_id"] = str(tel_job) if tel_job is not None else None
    if tel_job is not None and primary and str(tel_job) != primary:
        for key in list(row):
            if key in TELEMETRY_COLUMNS or key.startswith(TELEMETRY_PREFIXES):
                row[key] = None
        row["telemetry_job_id"] = None
        row["telemetry_not_this_job"] = str(tel_job)
    row["job_id"] = primary or None
    row["jobs"] = " ".join(sorted(job_ids, key=_job_key))
    row["n_jobs"] = len(job_ids)
    exit_status = outputs.get(primary) if primary else None
    if primary and primary in outputs:
        row["status"] = (
            "completed"
            if exit_status == 0
            else "no_status"
            if exit_status is None
            else "failed"
        )
    elif job_ids:
        row["status"] = "no_output"
    else:
        row["status"] = "not_run"
    row["exit_status"] = exit_status

    job_txt = (
        _read(os.path.join(run_dir, "telemetry", primary, "job.txt"))
        if primary
        else None
    )
    when = _start_time(meta, run_dir, primary, reg.offset, job_txt)
    row["start_utc"] = when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else None

    settings = _load_json(os.path.join(run_dir, "settings.json")) or {}
    stage = _load_json(os.path.join(run_dir, "settings-stage.json")) or {}
    script_path, script = _script(prefix, run_dir)
    row["path_script_ran"] = script_path

    # ---- software stack
    comp = {}
    exe_sim = re.search(r'^EXE_SIM="?([^"\n]+)"?', script, re.M)
    exe_stage = re.search(r'^EXE_STAGE="?([^"\n]+)"?', script, re.M)
    exe = exe_sim.group(1) if exe_sim else ((meta.get("command_line") or [None])[0])
    row["exe_sim"] = exe
    row["exe_stage"] = exe_stage.group(1) if exe_stage else None
    if exe:
        comp["gray-scott"] = reg.lookup("bindirs", os.path.dirname(exe), when)
    ldd_path = None
    for candidate in (
        [os.path.join(run_dir, "telemetry", primary, "ldd.txt")] if primary else []
    ):
        if os.path.exists(candidate):
            ldd_path = candidate
    # The exported captures count only when they are this job's (_tel_job.txt).
    exports_ours = bool(primary) and (
        (_read(prefix + "_tel_job.txt") or "").strip() == primary
    )
    if ldd_path is None and exports_ours and os.path.exists(prefix + "_tel_ldd.txt"):
        ldd_path = prefix + "_tel_ldd.txt"
    progs = _ldd(ldd_path) if ldd_path else None
    row["stack_source"] = (
        "ldd" if progs else ("metadata" if meta.get("libraries") else "script")
    )
    libs = {}
    if progs:
        for lib_map in progs.values():
            for name, target in lib_map.items():
                libs.setdefault(name, set()).add(target)
    else:
        # The simulation lists the libraries it loaded (metadata "libraries").
        for target in meta.get("libraries") or []:
            libs.setdefault(os.path.basename(target), set()).add(target)
    not_found = sorted(n for n, t in libs.items() if "not found" in " ".join(t))
    row["ldd_not_found"] = " ".join(not_found) or None
    for name, pattern in COMPONENT_LIBS:
        dirs = sorted(
            {
                os.path.dirname(t)
                for lib, ts in libs.items()
                if pattern.match(lib)
                for t in ts
                if t.startswith("/")
            }
        )
        if dirs:
            variants = sorted({reg.lookup("libdirs", d, when) for d in dirs})
            comp[name] = "+".join(variants)  # two in one job is itself a finding
    # OpenMP runtimes the programs load: two in one job (libgomp with
    # libcraymp) is how the CCE-built Ascent of 23-29 Nov shows in ldd.
    omp = sorted(
        {
            n.split(".so")[0]
            for n in libs
            if re.match(r"^lib(gomp|craymp|omp|iomp5)\.so", n)
        }
    )
    # "none" only from ldd, which lists every library: the simulation's
    # metadata list leaves the OpenMP runtimes out (run_metadata.cpp).
    comp["openmp"] = "+".join(omp) if omp else ("none" if progs else None)
    if comp["openmp"] is None:
        del comp["openmp"]
    cat_path = stage.get("catalyst_lib_path") or settings.get("catalyst_lib_path")
    uses_catalyst = "catalyst" in (
        stage.get("output_type") or settings.get("output_type") or ""
    ) or bool(re.search(r"catalyst", run_id))
    if cat_path and uses_catalyst:
        comp["catalyst"] = reg.lookup("catalyst", cat_path, when)
    pre = re.search(r"^export LD_PRELOAD=(\S*libdarshan[^:$\s]*)", script, re.M)
    comp["darshan"] = reg.lookup("darshan", pre.group(1), when) if pre else "none"
    modules = (
        _read(os.path.join(run_dir, "telemetry", primary, "modules.txt"))
        if primary
        else None
    )
    if modules is None and exports_ours:
        modules = _read(prefix + "_tel_modules.txt")
    if modules:
        mods = sorted(set(re.findall(r"\d+\)\s+(\S+)", modules)))
        comp["modules"] = _short_hash(mods)
        row["modules"] = " ".join(mods)
    row["build_mixed_runtimes"] = (
        "yes"
        if any(
            "+" in v
            for k, v in comp.items()
            if k in ("mpich", "adios2", "paraview", "ascent", "openmp")
        )
        else "no"
    )
    for name in (
        "gray-scott",
        "adios2",
        "paraview",
        "catalyst",
        "ascent",
        "conduit",
        "openmp",
        "mpich",
        "libfabric",
        "darshan",
        "modules",
    ):
        row["c_" + name.replace("-", "_")] = comp.get(name)
    row["stack_id"] = _short_hash(comp) if comp.get("gray-scott") else None
    row["stack_name"] = reg.stack_name(comp)
    row["_components"] = comp

    # ---- layout
    lay = _layout(script, settings) if script else {}
    if lay:
        lay["sampler"] = (
            reg.lookup("sampler", lay.pop("sampler_path"), when, default="unregistered")
            if lay.get("sampler_path")
            else "none"
        )
        lay.pop("sampler_path", None)
    for key, value in lay.items():
        row["l_" + key] = value
    row["layout_id"] = _short_hash(lay) if lay else None

    # ---- validity
    nodes = (meta.get("host") or {}).get("hostnames") or []
    m = re.search(r"^\s*NodeList=(\S+)", job_txt or "", re.M)
    if m and m.group(1) != "(null)":
        nodes = sorted(set(nodes) | set(corpus_index.expand_nodelist(m.group(1))))
    hits = reg.issues(row, comp, lay, settings, nodes, when)
    row["issues"] = " ".join(h["id"] for h in hits) or None
    row["issue_effects"] = (
        " ".join(sorted({h.get("effect", "note") for h in hits})) or None
    )
    row["superseded"] = 1 if slot else 0
    row["slot_reason"] = reg.slot_reason(slot)
    invalid = any(h.get("effect") == "invalid" for h in hits)
    row["valid"] = 0 if (invalid or row["status"] != "completed") else 1
    row["_issues"] = hits
    return row


# ------------------------------------------------------------------ output

ATTEMPT_FIRST = (
    "attempt_id",
    "id",
    "slot",
    "status",
    "exit_status",
    "valid",
    "superseded",
    "issues",
    "issue_effects",
    "slot_reason",
    "stack_id",
    "stack_name",
    "layout_id",
    "start_utc",
    "job_id",
    "jobs",
    "n_jobs",
    "sim_nodes",
    "stage_nodes",
    "repeat_of",
    "repeat",
)

QUERIES = {
    "stacks": "select stack_id, stack_name, components, attempts, completed, current_valid "
    "from stacks order by attempts desc",
    "valid-current": "select id, stack_id, layout_id, writer_total_step_s, reader_total_step_s "
    "from attempts where valid=1 and superseded=0 order by id",
    "by-stack": "select stack_id, stack_name, c_gray_scott, c_adios2, c_catalyst, c_ascent, c_conduit, "
    "count(*) n, sum(status='completed') ok, sum(valid=1 and superseded=0) valid_current "
    "from attempts group by stack_id order by n desc",
    "issues": "select issue_id, effect, count(*) n, sum(superseded=0) current, note from attempt_issues "
    "join issues using(issue_id) group by issue_id order by n desc",
    "unregistered": "select kind, key, attempts from unregistered order by attempts desc",
    "status": "select slot='' current, status, count(*) n from attempts group by 1, 2 order by 1 desc, 3 desc",
}


def write_db(path, rows, reg):
    """Write the catalog to path.tmp, then move it over path: a failure
    partway leaves the previous catalog in place."""
    final, path = path, path + ".tmp"
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    cols = list(ATTEMPT_FIRST)
    for row in rows:
        for key in row:
            if not key.startswith("_") and key not in cols:
                cols.append(key)
    db.execute("create table attempts (%s)" % ", ".join('"%s"' % c for c in cols))
    db.executemany(
        "insert into attempts values (%s)" % ", ".join("?" * len(cols)),
        [[_cell(row.get(c)) for c in cols] for row in rows],
    )
    db.execute("create table components (attempt_id, component, variant)")
    db.executemany(
        "insert into components values (?,?,?)",
        [
            (r["attempt_id"], k, v)
            for r in rows
            for k, v in sorted(r["_components"].items())
        ],
    )
    db.execute("create table issues (issue_id primary key, effect, note)")
    db.executemany(
        "insert into issues values (?,?,?)",
        [
            (i["id"], i.get("effect", "note"), i.get("note"))
            for i in reg.data.get("issues") or []
        ],
    )
    db.execute("create table attempt_issues (attempt_id, issue_id, superseded)")
    db.executemany(
        "insert into attempt_issues values (?,?,?)",
        [
            (r["attempt_id"], h["id"], r["superseded"])
            for r in rows
            for h in r["_issues"]
        ],
    )
    stacks = {}
    for r in rows:
        if not r.get("stack_id"):
            continue
        s = stacks.setdefault(
            r["stack_id"],
            {
                "name": r.get("stack_name"),
                "components": r["_components"],
                "n": 0,
                "ok": 0,
                "cv": 0,
            },
        )
        s["n"] += 1
        s["ok"] += r["status"] == "completed"
        s["cv"] += r["valid"] == 1 and not r["superseded"]
    db.execute(
        "create table stacks (stack_id primary key, stack_name, components, attempts, completed, current_valid)"
    )
    db.executemany(
        "insert into stacks values (?,?,?,?,?,?)",
        [
            (
                k,
                v["name"],
                json.dumps(v["components"], sort_keys=True),
                v["n"],
                v["ok"],
                v["cv"],
            )
            for k, v in stacks.items()
        ],
    )
    db.execute("create table unregistered (kind, key, attempts)")
    db.executemany(
        "insert into unregistered values (?,?,?)",
        [(k[0], k[1], n) for k, n in reg.unregistered.items()],
    )
    db.execute("create table meta (key primary key, value)")
    db.executemany(
        "insert into meta values (?,?)",
        [
            ("schema", str(SCHEMA)),
            ("built_utc", datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")),
            ("registry_hash", _short_hash(reg.data)),
        ],
    )
    db.execute("create index attempts_id on attempts(id)")
    db.commit()
    db.close()
    os.replace(path, final)
    return cols


def _cell(value):
    if value is None or isinstance(value, (int, float, str)):
        return value
    return json.dumps(value, sort_keys=True)


def run_query(db_path, sql):
    db = sqlite3.connect(db_path)
    cur = db.execute(sql)
    names = [d[0] for d in cur.description]
    out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    out.writerow(names)
    for rec in cur:
        out.writerow(["" if v is None else v for v in rec])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("runs_dirs", nargs="*")
    ap.add_argument("--registry")
    ap.add_argument("--db", required=False)
    ap.add_argument("--csv")
    ap.add_argument("--topology")
    ap.add_argument("--query", choices=sorted(QUERIES))
    ap.add_argument("--sql")
    ap.add_argument("--help-registry", action="store_true")
    args = ap.parse_args(argv)
    if args.help_registry:
        print(REGISTRY_HELP)
        return 0
    if not args.db:
        ap.error("--db is required")
    if args.query or args.sql:
        run_query(args.db, args.sql or QUERIES[args.query])
        return 0
    if not args.runs_dirs:
        ap.error("give at least one runs directory")
    reg = Registry(_load_json(args.registry) if args.registry else {})
    if args.registry and not reg.data:
        ap.error("cannot read the registry " + args.registry)
    topo = corpus_index._topology(args.topology) if args.topology else None
    rows = []
    seen = {}
    for runs_dir in args.runs_dirs:
        for run_id, slot, results_dir, run_dir in find_attempts(runs_dir):
            row = index_attempt(reg, run_id, slot, results_dir, run_dir, topo)
            if row["attempt_id"] in seen:
                # Two roots with the same run would mix their component and
                # issue rows on attempt_id; stop before the catalog is replaced.
                ap.error(
                    "attempt %s is in both %s and %s"
                    % (row["attempt_id"], seen[row["attempt_id"]], run_dir)
                )
            seen[row["attempt_id"]] = run_dir
            rows.append(row)
    cols = write_db(args.db, rows, reg)
    if args.csv:
        with open(args.csv, "w", newline="") as handle:
            w = csv.writer(handle)
            w.writerow(cols)
            for r in rows:
                w.writerow(["" if r.get(c) is None else _cell(r.get(c)) for c in cols])
    n_cur = sum(1 for r in rows if not r["slot"])
    print(
        "%d attempts (%d current, %d set aside), %d stacks, %d unregistered paths -> %s"
        % (
            len(rows),
            n_cur,
            len(rows) - n_cur,
            len({r["stack_id"] for r in rows if r.get("stack_id")}),
            len(reg.unregistered),
            args.db,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
