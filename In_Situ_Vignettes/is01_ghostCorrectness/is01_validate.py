#!/usr/bin/env python3
#
# Visualization Vignettes -- In Situ Vignettes
#
# is01_validate.py
#
# Independent verdict on is01_ghostCorrectness, from the exit code AND the
# log, at several rank counts. Beyond is00's rules (no FAIL line, every
# required check reported, a summary line), it checks the one property that
# makes the vignette worth having: the threshold cell count and volume are
# the same at every rank count, read from the vignette's own output, so a
# change that moved the reference along with the result is still caught.
#
import argparse
import re
import shutil
import subprocess
import sys

CHECK_RE = re.compile(r"^\s*\[(PASS|FAIL|SKIP)\]\s+(.*?)\s*$")
SUMMARY_RE = re.compile(r"=== .* (ALL CHECKS PASSED|\d+ CHECK\(S\) FAILED) ===")
VOLUME_RE = re.compile(
    r"threshold volume equals the one-rank reference\s+(\d+) cells, ([0-9.]+)"
)

REQUIRED = [
    "every rank has a non-empty block",
    "block interiors add up to the global grid",
    "every global cell is owned exactly once",
    "halo points hold the neighbours' values",
    "threshold volume equals the one-rank reference",
    "mesh passes blueprint::mesh::verify",
]


def run(binary, mpiexec, ranks, timeout):
    cmd = [binary]
    if ranks > 1:
        if not mpiexec or not shutil.which(mpiexec):
            print(f"error: mpiexec '{mpiexec}' not usable for a {ranks}-rank run")
            return None
        cmd = [mpiexec, "-n", str(ranks), binary]
    cmd.append("--global=37")
    print(f"Executing: {' '.join(cmd)}")
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        print(f"error: exceeded {timeout}s (a hung collective is a bug, not a skip)")
        return None


def judge(log, returncode):
    failures, seen, volume = [], {}, None
    if returncode != 0:
        failures.append(f"non-zero exit code {returncode}")
    for line in log.splitlines():
        m = CHECK_RE.match(line)
        if m:
            status, name = m.groups()
            key = next((r for r in REQUIRED if name.startswith(r)), name)
            seen[key] = status
            if status == "FAIL":
                failures.append(f"check reported FAIL: {name}")
        v = VOLUME_RE.search(line)
        if v:
            volume = (int(v.group(1)), v.group(2))
    for required in REQUIRED:
        if required not in seen:
            failures.append(f"required check never reported: {required}")
    if not SUMMARY_RE.search(log):
        failures.append("vignette did not print a summary line")
    return failures, volume


def main():
    p = argparse.ArgumentParser(description="Validate is01_ghostCorrectness output.")
    p.add_argument("--binary", required=True)
    p.add_argument("--mpiexec", default="mpiexec")
    p.add_argument("--ranks", type=int, nargs="+", default=[1, 3])
    p.add_argument("--timeout", type=int, default=600)
    args = p.parse_args()

    failures, volumes = [], {}
    for ranks in args.ranks:
        proc = run(args.binary, args.mpiexec, ranks, args.timeout)
        if proc is None:
            failures.append(f"{ranks} ranks: did not finish")
            continue
        log = proc.stdout + proc.stderr
        print(log)
        found, volume = judge(log, proc.returncode)
        failures += [f"{ranks} ranks: {f}" for f in found]
        volumes[ranks] = volume
    if len({v for v in volumes.values()}) > 1:
        failures.append(
            f"threshold count and volume differ between rank counts: {volumes}"
        )

    print("-" * 68)
    if failures:
        print("is01_ghostCorrectness.validate: FAILED")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(
        f"is01_ghostCorrectness.validate: PASSED at {args.ranks} ranks, threshold {volumes}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
