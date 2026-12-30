"""Summarise a run's telemetry (--telemetry) into one JSON file.

Usage: summarize_telemetry.py <telemetry_dir> <out.json>

Reads the per-node CSV files node_sampler.sh wrote (<telemetry_dir>/nodes)
and the Slurm step accounting the reduction job saved (<telemetry_dir>/
sacct.txt), and writes per-run totals:

* energy: node, CPU and memory joules over the sampled interval, from the
  differences of Cray pm_counters' cumulative counters per node, summed over
  nodes; mean and peak node power.
* CPU: per-node mean utilisation from /proc/stat differences.
* NIC: bytes sent and received, and the NACK and retry counter increases.
* Run totals, likewise, only when every allocated node (scontrol's NodeList
  in job.txt, or else the steps' node lists) has usable samples.
* Non-finite values (nan, inf) count as missing, and a counter needs values
  at both ends of the sampled interval.
* A last line without its newline is dropped: the sampler was killed while
  it wrote it.
* nodes_ended_early: the nodes whose last sample came before the run ended
  (PHASE run_end), or without that marker over 5 s before the median node's,
  with the seconds missing. They still count as sampled, and the run totals
  hold only what they recorded; a node that failed or a sampler that stopped
  shows up here.
* sample_gap_max_s: the longest time between two samples, per node and over
  all nodes. A gap in the middle leaves the energy totals right (the last
  minus the first counter value), but the mean and peak power and the peak
  memory miss what happened in it, and a phase that starts or ends in it
  has its energy interpolated across the gap.
* Steps whose node list is not fully covered by samples get no sampled
  figures (nodes_expected and nodes_sampled say why).
* Slurm: each numbered step's elapsed time, CPU seconds, peak task memory
  and ConsumedEnergyRaw, as sacct reported them, plus the sampled energy,
  mean power and CPU use of that step's nodes. An in transit run is one
  heterogeneous step: N+0 is the simulation, N+1 the reader (N is 1 with only
  the sampler before it, 3 with the platform probes too). Shaheen's
  accounting reports no CPU or energy for the reader component (measured
  15 Nov 2026), so its nodes' sampled figures are the only ones.

* Phases (#254): energy between the job's PHASE markers (phases.txt, the
  "PHASE <name> <unix time>" lines of the job output), from each node's
  cumulative pm_counters interpolated at the two marker times, summed over
  nodes: "idle" (idle_start to idle_end, the sampler alone before the run)
  and "run" (run_start to run_end). Only when every allocated node has
  samples covering both times; mean node power = energy / (time x nodes).
* Slurm step memory and CPU from the job's cgroup tree (#254;
  nodes/cgroup/<node>.steps.csv and .taskpeak.csv): per step, the highest
  memory.current of any node and the sum of each node's highest, anon /
  file / shmem at those peaks, the CPU seconds the step used between each
  node's first and last sample (cpu_s_sampled, with cpu_sampled_from/to:
  not the step's lifetime total), and the highest memory.peak of any one
  task (rank). Sums only when every node sacct lists for the step has
  samples (nodes_expected). Unlike sacct these cover the in transit reader.
  A phase whose counter goes down on a node (a reset) has no energy.

Counters that go backwards (a reset) are treated as missing for that node.
Only the standard library is used, so it runs in any Python 3.
"""

import csv
import glob
import json
import math
import os
import re
import statistics
import sys

ENERGY_KEYS = ("pm_energy", "pm_cpu_energy", "pm_memory_energy")
CPU_KEYS = (
    "cpu_user",
    "cpu_nice",
    "cpu_system",
    "cpu_idle",
    "cpu_iowait",
    "cpu_irq",
    "cpu_softirq",
)
NIC_PREFIX = "nic_"


def _num(text):
    """A finite float, or None (blank, unreadable, nan or inf)."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _rows(path):
    """A sampler file's rows, without a last line cut off while written."""
    with open(path, newline="") as handle:
        lines = handle.read().splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines.pop()
    return list(csv.DictReader(lines))


def _increase(rows, key):
    """Last minus first value of a cumulative counter, or None.

    None too if the counter went backwards anywhere (a reset), not only
    between the first and last samples.
    """
    values = [_num(r.get(key)) for r in rows]
    # Both ends must be present: a difference over a shorter span than the
    # node's interval_s would be added to other nodes' full-interval ones.
    if len(values) < 2 or values[0] is None or values[-1] is None:
        return None
    present = [v for v in values if v is not None]
    if any(b < a for a, b in zip(present, present[1:])):
        return None
    return values[-1] - values[0]


def summarize_node(path, keep=None):
    rows = _rows(path)
    if keep is not None:
        keep[os.path.splitext(os.path.basename(path))[0]] = rows
    node = {"node": os.path.splitext(os.path.basename(path))[0], "samples": len(rows)}
    if len(rows) < 2:
        return node
    t0, t1 = _num(rows[0]["time_s"]), _num(rows[-1]["time_s"])
    node["interval_s"] = (
        round(t1 - t0, 3) if t0 is not None and t1 is not None else None
    )
    times = [t for t in (_num(r["time_s"]) for r in rows) if t is not None]
    if len(times) >= 2:
        node["sample_gap_max_s"] = round(
            max(b - a for a, b in zip(times, times[1:])), 1
        )
    for key in ENERGY_KEYS:
        node[key.replace("pm_", "") + "_j"] = _increase(rows, key)
    powers = [_num(r.get("pm_power")) for r in rows]
    powers = [p for p in powers if p is not None]
    if powers:
        node["power_mean_w"] = round(sum(powers) / len(powers), 1)
        node["power_max_w"] = max(powers)
    ticks = {k: _increase(rows, k) for k in CPU_KEYS}
    if all(v is not None for v in ticks.values()):
        total = sum(ticks.values())
        busy = total - ticks["cpu_idle"] - ticks["cpu_iowait"]
        node["cpu_busy_fraction"] = round(busy / total, 4) if total else None
    for key in rows[0]:
        if key.startswith(NIC_PREFIX):
            node[key] = _increase(rows, key)
    return node


def _at(rows, key, when):
    """A cumulative counter linearly interpolated at time `when`, or None
    when `when` is outside the node's samples or a neighbour is missing."""
    prev = None
    for row in rows:
        t, v = _num(row.get("time_s")), _num(row.get(key))
        if t is None:
            continue
        if t >= when:
            if v is None:
                return None
            if t == when:
                return v
            if prev is None:
                return None
            (t0, v0) = prev
            return v0 + (v - v0) * (when - t0) / (t - t0)
        prev = (t, v) if v is not None else None
    return None


def read_phases(path):
    """{name: unix time} from 'PHASE <name> <time>' lines (later ones win)."""
    phases = {}
    if not os.path.exists(path):
        return phases
    with open(path, errors="replace") as handle:
        for line in handle:
            parts = line.split()
            if len(parts) >= 3 and parts[0] == "PHASE":
                value = _num(parts[2])
                if value is not None:
                    phases[parts[1]] = value
    return phases


PHASE_SPANS = (("idle", "idle_start", "idle_end"), ("run", "run_start", "run_end"))


def _monotonic_around(rows, key, t0, t1):
    """True when the counter never goes down from the last sample at or
    before t0 to the first at or after t1 (a reset inside a phase makes the
    difference of its two ends meaningless)."""
    span = []
    for row in rows:
        t, v = _num(row.get("time_s")), _num(row.get(key))
        if t is None:
            continue
        if t <= t0:
            span = [v]
        elif t < t1:
            span.append(v)
        else:
            span.append(v)
            break
    values = [v for v in span if v is not None]
    return all(b >= a for a, b in zip(values, values[1:]))


def phase_energy(node_rows, phases, covered):
    """Energy per phase, summed over nodes (see the module notes)."""
    out = {}
    for name, start, end in PHASE_SPANS:
        t0, t1 = phases.get(start), phases.get(end)
        if t0 is None or t1 is None or t1 <= t0:
            continue
        span = {"start": t0, "end": t1, "seconds": round(t1 - t0, 3)}
        for key in ENERGY_KEYS:
            per_node = []
            for rows in node_rows.values():
                a, b = _at(rows, key, t0), _at(rows, key, t1)
                ok_node = (
                    a is not None
                    and b is not None
                    and _monotonic_around(rows, key, t0, t1)
                )
                per_node.append(b - a if ok_node else None)
            ok = (
                covered and per_node and all(v is not None and v >= 0 for v in per_node)
            )
            span[key.replace("pm_", "") + "_j"] = (
                round(sum(per_node), 1) if ok else None
            )
        e = span["energy_j"]
        span["node_power_mean_w"] = (
            round(e / ((t1 - t0) * len(node_rows)), 1) if e is not None else None
        )
        out[name] = span
    return out


# How far a node's last sample may lie before the median node's when the run
# has no PHASE run_end (a killed job): the samplers do not stop in step.
END_SPREAD_S = 5


def ended_early(node_rows, phases):
    """{node: seconds} for nodes whose samples stop before the run's end."""
    last = {}
    for node, rows in node_rows.items():
        times = [t for t in (_num(r.get("time_s")) for r in rows) if t is not None]
        if times:
            last[node] = times[-1]
    if not last:
        return {}
    end = phases.get("run_end")
    if end is None:
        end = statistics.median(last.values())
        limit = end - END_SPREAD_S
    else:
        limit = end
    return {n: round(end - t, 1) for n, t in sorted(last.items()) if t < limit}


def _int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _het_components(steps):
    """{"3": {node: "3+0", ...}} from sacct's het step components: the
    simulation and the reader of an MPMD launch share one step number (and
    one cgroup step directory name) on different nodes."""
    out = {}
    for step in steps or ():
        suffix = step["step"].split(".", 1)[1] if "." in step["step"] else ""
        m = re.fullmatch(r"(\d+)\+\d+", suffix)
        if m:
            for node in expand_nodelist(step.get("node_list")):
                out.setdefault(m.group(1), {})[node] = suffix
    return out


def cgroup_steps(tel_dir, steps=None):
    """Per Slurm step memory and CPU from the cgroup files (module notes).
    A het step is reported per component ("3+0", "3+1") by its nodes."""
    het = _het_components(steps)
    per = {}  # step -> {"nodes": {node: {...}}, "task_peak": int}
    for path in sorted(
        glob.glob(os.path.join(tel_dir, "nodes", "cgroup", "*.steps.csv"))
    ):
        node = os.path.basename(path)[: -len(".steps.csv")]
        for row in _rows(path):
            st = row.get("step")
            mem = _int(row.get("mem_current"))
            if not st or mem is None:
                continue
            st = het.get(st, {}).get(node, st)
            n = per.setdefault(st, {"nodes": {}, "task_peak": None})[
                "nodes"
            ].setdefault(node, {"peak": -1, "cpu": []})
            if mem > n["peak"]:
                n.update(
                    peak=mem,
                    anon=_int(row.get("anon")),
                    file=_int(row.get("file")),
                    shmem=_int(row.get("shmem")),
                )
            cpu = _int(row.get("cpu_usage_usec"))
            t = _num(row.get("time_s"))
            if cpu is not None and t is not None:
                n["cpu"].append((t, cpu))
    for path in sorted(
        glob.glob(os.path.join(tel_dir, "nodes", "cgroup", "*.taskpeak.csv"))
    ):
        node = os.path.basename(path)[: -len(".taskpeak.csv")]
        for row in _rows(path):
            st, pk = row.get("step"), _int(row.get("memory_peak"))
            # Ranks only: older exports also carry Slurm's task_special.
            if not str(row.get("task") or "").isdigit():
                continue
            st = het.get(st, {}).get(node, st)
            if st in per and pk is not None:
                cur = per[st]["task_peak"]
                per[st]["task_peak"] = pk if cur is None else max(cur, pk)
    expected = _step_nodes(steps)
    out = {}
    for st, d in sorted(per.items()):
        nodes = d["nodes"]
        want = expected.get(st)
        # Totals over a step's nodes only when every node it ran on (sacct's
        # node list) has samples, as for the Slurm steps; the highest single
        # node and task are kept either way.
        # Sums only against a known, nonempty node list: without one,
        # coverage cannot be established (CodeRabbit on #262).
        complete = bool(want) and set(want) <= set(nodes)
        top = max(nodes.values(), key=lambda n: n["peak"])
        windows = [n["cpu"] for n in nodes.values() if len(n["cpu"]) >= 2]
        cpu = sum(w[-1][1] - w[0][1] for w in windows)
        out[st] = {
            "nodes_sampled": len(nodes),
            "nodes_expected": len(want) if want is not None else None,
            "mem_peak_node_max_bytes": top["peak"],
            "mem_peak_node_max_anon_bytes": top.get("anon"),
            "mem_peak_node_max_file_bytes": top.get("file"),
            "mem_peak_node_max_shmem_bytes": top.get("shmem"),
            "mem_peak_nodes_sum_bytes": sum(n["peak"] for n in nodes.values())
            if complete
            else None,
            # CPU time used between each node's first and last sample of the
            # step, not the step's lifetime total: what ran before the first
            # sample or after the last is not in it.
            "cpu_s_sampled": round(cpu / 1e6, 3)
            if complete and len(windows) == len(nodes)
            else None,
            "cpu_sampled_from": min(w[0][0] for w in windows) if windows else None,
            "cpu_sampled_to": max(w[-1][0] for w in windows) if windows else None,
            "task_memory_peak_max_bytes": d["task_peak"],
        }
    return out


def _step_nodes(steps):
    """{cgroup step key: [nodes]} from sacct: "3" for step 3, "3+1" for a
    het component."""
    out = {}
    for step in steps or ():
        suffix = step["step"].split(".", 1)[1] if "." in step["step"] else ""
        if re.fullmatch(r"\d+(\+\d+)?", suffix):
            out[suffix] = expand_nodelist(step.get("node_list"))
    return out


def expand_nodelist(text):
    """'nid[04513-04515,04597]' -> ['nid04513', 'nid04514', 'nid04515', 'nid04597']."""
    names = []
    for prefix, ranges, single in re.findall(
        # The prefix may hold digits (gpu214-[06,10], x1000c0s1b0n[0-1]).
        r"([^,\[\]]+)\[([^\]]*)\]|([^,\[\]]+)",
        text or "",
    ):
        if single:
            names.append(single.strip())
            continue
        for part in ranges.split(","):
            if "-" in part:
                lo, hi = part.split("-", 1)
                width = len(lo)
                names.extend(
                    "{0}{1:0{2}d}".format(prefix, i, width)
                    for i in range(int(lo), int(hi) + 1)
                )
            elif part:
                names.append(prefix + part)
    return names


def allocated_nodes(tel_dir, steps):
    """The run's allocated node names: scontrol's NodeList in job.txt, or
    else every node a numbered step ran on. None if neither is known."""
    path = os.path.join(tel_dir, "job.txt")
    if os.path.exists(path):
        match = re.search(r"\sNodeList=(\S+)", open(path).read())
        if match and match.group(1) != "(null)":
            return expand_nodelist(match.group(1))
    names = {h for step in steps for h in expand_nodelist(step.get("node_list"))}
    return sorted(names) or None


def read_sacct(path):
    """Numbered steps from `sacct -P` output with a header line."""
    if not os.path.exists(path):
        return []
    with open(path, newline="") as handle:
        reader = csv.DictReader(handle, delimiter="|")
        steps = []
        for row in reader:
            step = row.get("JobIDRaw", "")
            suffix = step.split(".", 1)[1] if "." in step else ""
            if not re.fullmatch(r"\d+(\+\d+)?", suffix):
                continue  # the job itself, .batch, .extern
            steps.append(
                {
                    "step": step,
                    "name": row.get("JobName"),
                    "state": row.get("State"),
                    "nodes": row.get("NNodes"),
                    "tasks": row.get("NTasks"),
                    "elapsed": row.get("Elapsed"),
                    "total_cpu": row.get("TotalCPU"),
                    "max_rss": row.get("MaxRSS"),
                    "consumed_energy_j": _num(row.get("ConsumedEnergyRaw")),
                    "ave_cpu_freq": row.get("AveCPUFreq"),
                    "node_list": row.get("NodeList"),
                }
            )
        return steps


def main(argv):
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[2])
        return 2
    tel_dir, out_path = argv[1], argv[2]
    node_rows = {}
    nodes = [
        summarize_node(p, node_rows)
        for p in sorted(glob.glob(os.path.join(tel_dir, "nodes", "*.csv")))
    ]
    # A node with fewer than two samples has no differences to report, and
    # a run with none such has no telemetry: fail rather than publish one.
    nodes = [n for n in nodes if n.get("samples", 0) >= 2]
    if not nodes:
        print("telemetry: no node has two or more samples; no summary written")
        return 1
    steps = read_sacct(os.path.join(tel_dir, "sacct.txt"))
    expected = allocated_nodes(tel_dir, steps)
    sampled = {n["node"] for n in nodes}
    covered = expected is not None and set(expected) <= sampled
    totals = {
        "nodes_sampled": len(nodes),
        "nodes_expected": len(expected) if expected is not None else None,
    }
    # Run totals, like step totals, only when every allocated node has
    # usable samples: a sum over some of them would look like the run's.
    for key in ("energy_j", "cpu_energy_j", "memory_energy_j"):
        values = [n.get(key) for n in nodes]
        totals[key] = (
            sum(values)
            if covered and values and all(v is not None for v in values)
            else None
        )
    powers = [n["power_mean_w"] for n in nodes if "power_mean_w" in n]
    totals["node_power_mean_w"] = (
        round(sum(powers) / len(powers), 1) if powers else None
    )
    nic_keys = sorted({k for n in nodes for k in n if k.startswith(NIC_PREFIX)})
    for key in nic_keys:
        values = [n.get(key) for n in nodes]
        totals[key] = (
            sum(values) if covered and all(v is not None for v in values) else None
        )
    by_name = {n["node"]: n for n in nodes}
    for step in steps:
        expected = expand_nodelist(step.get("node_list"))
        mine = [by_name[h] for h in expected if h in by_name]
        step["nodes_expected"] = len(expected)
        step["nodes_sampled"] = len(mine)
        if not expected or len(mine) < len(expected):
            # Totals over some of a step's nodes would look complete.
            step["sampled_energy_j"] = None
            step["sampled_power_mean_w"] = None
            step["sampled_cpu_busy_fraction"] = None
            continue
        energies = [n.get("energy_j") for n in mine]
        step["sampled_energy_j"] = (
            sum(energies) if mine and all(e is not None for e in energies) else None
        )
        powers = [n["power_mean_w"] for n in mine if "power_mean_w" in n]
        step["sampled_power_mean_w"] = (
            round(sum(powers) / len(powers), 1) if powers else None
        )
        busy = [
            n["cpu_busy_fraction"]
            for n in mine
            if n.get("cpu_busy_fraction") is not None
        ]
        step["sampled_cpu_busy_fraction"] = (
            round(sum(busy) / len(busy), 4) if busy else None
        )
    job_file = os.path.join(tel_dir, "job_id")
    usable = {n["node"] for n in nodes}
    node_rows = {k: v for k, v in node_rows.items() if k in usable}
    phases = read_phases(os.path.join(tel_dir, "phases.txt"))
    early = ended_early(node_rows, phases)
    totals["nodes_ended_early"] = len(early)
    gaps = [n["sample_gap_max_s"] for n in nodes if "sample_gap_max_s" in n]
    totals["sample_gap_max_s"] = max(gaps) if gaps else None
    summary = {
        "job_id": open(job_file).read().strip() if os.path.exists(job_file) else None,
        "totals": totals,
        "slurm_steps": steps,
        "nodes": nodes,
        "nodes_ended_early": early,
        "phases": phase_energy(node_rows, phases, covered),
        "cgroup_steps": cgroup_steps(tel_dir, steps),
    }
    with open(out_path, "w") as handle:
        json.dump(summary, handle, indent=1, allow_nan=False)
    print(
        "telemetry: {0} nodes, {1} J, mean node power {2} W, "
        "longest gap between samples {3} s".format(
            totals["nodes_sampled"],
            totals["energy_j"],
            totals["node_power_mean_w"],
            totals["sample_gap_max_s"],
        )
    )
    if early:
        worst = max(early, key=early.get)
        print(
            "telemetry: WARNING: the samples of {0} of {1} nodes end before the "
            "run does ({2}: {3} s); the totals miss that part".format(
                len(early), len(nodes), worst, early[worst]
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
