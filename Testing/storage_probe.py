#!/usr/bin/env python3
#
# Visualization Vignettes
#
# storage_probe.py -- how fast the file system answered just before a vignette
#
# The 30 Nov 2026 recorded run on Shaheen and Ibex took 5 to 15 s longer per
# vignette than on 23-24 Nov, with the same code and the vignettes' own CPU
# time unchanged. Test jobs the same afternoon ran at normal speed and ruled
# out the harness and Slurm's settings, so the wait came from the machines
# at 03:00, most likely the shared file system (our own sweep was writing to
# Shaheen's /scratch at the time, and ex07, which reads its data from there,
# still swung from 3 to 16 s that afternoon). Nothing in the record could say
# so after the fact.
#
# So before each vignette the harness times three small operations against
# the file systems the vignette uses, and records them beside the load
# average. A slow probe marks a run whose times say more about the machine
# than about the vignette; test_suite.py flags it and the run can be
# repeated later. The probe takes a few milliseconds on a healthy file
# system, and its time is subtracted from execution_time (metrics.py), so
# the vignette's time does not change.
#
#   metadata  stat() and open() of a data file the suites read
#   read      READ_BYTES of that file, its page cache dropped first where
#             the platform allows (posix_fadvise DONTNEED), so the read
#             reaches the file system instead of memory
#   write     WRITE_BYTES written and fsync()ed in the run's output
#             directory, then removed
#
# Standard library only.
#
# Author: James Kress, <james@jameskress.com>

import glob
import os
import tempfile
import time

READ_BYTES = 4 * 2**20
WRITE_BYTES = 64 * 2**10
# A data file every suite run has: shipped with the repository, 11 MB.
PROBE_FILE = "noise.silo"

# Above these the probe is "slow": a run started then is worth repeating.
# Measured 30 Nov 2026 from the login nodes (five probes each):
#   workstation            metadata 0.01 ms  read 3-4 ms     write 0.5-1.6 ms
#   Ibex /ibex/scratch     metadata 0.1 ms   read 4.6-5.7 ms write 1.3-4.3 ms
#   Shaheen /scratch while our sweep ran on 2045 nodes:
#                          metadata 220-290  read 18-244     write 730-820 ms
# The limits sit between: far above a healthy file system's jitter, well
# below the state that slowed the 30 Nov recorded run.
SLOW_MS = {
    "storage_probe_meta_ms": 100.0,
    "storage_probe_read_ms": 1000.0,
    "storage_probe_write_ms": 500.0,
}


# The software tree the tool loads from (1 Dec 2026). The re-record that
# night ran with /scratch quiet (stat and open 0.3 ms) and was still 4 to 15
# times slower: ParaView and VisIt load from /sw/vis2, one NFS volume both
# clusters mount, and at 04:09 `pvbatch --version` took 8.6 to 37 s and a
# listing of ParaView's Python files 116 to 133 s. Every vignette starts the
# tool and imports its Python, so this is timed too: a listing of the
# install's lib/ with a stat() of up to SW_FILES entries (the metadata
# pattern of library loading and Python imports), and a READ_BYTES read of
# its largest such file with the cache dropped. Optional: where the install
# cannot be found the figures are left out, not reported as a failure.
# Measured the same morning (05:15, three probes each):
#   workstation, local disk   metadata 0.5 ms        read 4.7-5 ms
#   Ibex /sw/vis2             metadata 22-114 ms     read 290-624 ms
#   Shaheen /sw/vis2          metadata 60-1613 ms    read 24-154 ms
# The limits are provisional until daytime figures are in.
SW_FILES = 50
SW_SLOW_MS = {
    "storage_probe_sw_meta_ms": 500.0,
    "storage_probe_sw_read_ms": 1000.0,
}
# Every figure the probe can flag (the summary aggregates by these names).
ALL_SLOW_MS = dict(SLOW_MS, **SW_SLOW_MS)
TOOLS = ("pvbatch", "pvpython", "visit")


def real_executable(path):
    """The tool binary behind `path`. The cluster suites put a small wrapper
    script on PATH (`exec <install>/bin/pvbatch "$@"`); follow it once."""
    try:
        if os.path.getsize(path) > 64 * 2**10:
            return os.path.realpath(path)
        with open(path, "r", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return None
    for line in reversed(text.splitlines()):
        parts = line.strip().split()
        if parts[:1] == ["exec"] and len(parts) > 1:
            target = parts[1].strip("'\"")
            if os.path.basename(target).split(".")[0] in TOOLS and os.path.isfile(
                target
            ):
                return os.path.realpath(target)
    return os.path.realpath(path)


def software_root(cmd):
    """The install directory of the tool a vignette command runs, or None:
    the parent of the bin/ holding the first pvbatch, pvpython or visit."""
    for part in cmd or ():
        name = os.path.basename(str(part)).lower()
        if name.split(".")[0] in TOOLS and os.path.isfile(str(part)):
            exe = real_executable(str(part))
            if not exe:
                return None
            here = os.path.dirname(exe)
            # ParaView and Linux tools: <root>/bin/<tool> with <root>/lib.
            # VisIt on Linux: <root>/bin/visit with <root>/<version>/<arch>/lib.
            # Windows: <root>/<tool>.exe with <root>/lib.
            candidates = [os.path.dirname(here), here]
            candidates += sorted(
                glob.glob(os.path.join(os.path.dirname(here), "*", "*"))
            )
            for root in candidates:
                if os.path.isdir(os.path.join(root, "lib")):
                    return root
            return None
    return None


def _probe_software(root, out):
    """Add the software tree's figures to `out` (may raise OSError)."""
    lib = os.path.join(root, "lib")
    t = time.perf_counter()
    largest, size = None, -1
    with os.scandir(lib) as entries:
        for count, entry in enumerate(entries):
            if count >= SW_FILES:
                break
            info = entry.stat()
            if entry.is_file() and info.st_size > size:
                largest, size = entry.path, info.st_size
    fd = os.open(largest, os.O_RDONLY) if largest else None
    # The open is metadata too: a slow open must be flagged here, not lost
    # between the two timers (CodeRabbit on #219).
    out["storage_probe_sw_meta_ms"] = _ms(t)
    if fd is not None:
        try:
            if hasattr(os, "posix_fadvise"):
                try:
                    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                except OSError:
                    pass
            t = time.perf_counter()
            remaining = READ_BYTES
            while remaining > 0:
                chunk = os.read(fd, min(2**20, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            out["storage_probe_sw_read_ms"] = _ms(t)
        finally:
            os.close(fd)


def _ms(start):
    return round((time.perf_counter() - start) * 1000.0, 2)


def _why(exc):
    """An error without the path in it: the record is published."""
    reason = exc.strerror or str(exc)
    if "/" in reason or "\\" in reason:
        reason = "no reason given"
    return "{0}: {1}".format(type(exc).__name__, reason)


def probe(data_dir, write_dir, software=None, cmd=None):
    """{field: value} for one probe. Never raises: a probe that fails must not
    stop the vignette.

    storage_probe_s, the probe's whole time, is always given once the probe
    has touched the file system, so metrics.py can take it off execution_time
    even when a step failed after waiting (CodeRabbit on #219). A probe that
    could not measure says why in storage_probe_error.
    """
    if not data_dir or not write_dir:
        return {}
    path = os.path.join(data_dir, PROBE_FILE)
    out = {}
    began = time.perf_counter()
    try:
        # The first lookup is part of the metadata time: on a slow file
        # system it is the slow part, and it must be neither missed nor
        # charged to the vignette.
        t = time.perf_counter()
        if not os.path.isfile(path) or not os.path.isdir(write_dir):
            out["storage_probe_error"] = "no {0} in the data directory".format(
                PROBE_FILE
            )
            return out
        fd = os.open(path, os.O_RDONLY)
        out["storage_probe_meta_ms"] = _ms(t)
        try:
            uncached = False
            if hasattr(os, "posix_fadvise"):
                try:
                    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                    uncached = True
                except OSError:
                    pass
            t = time.perf_counter()
            remaining = READ_BYTES
            while remaining > 0:
                chunk = os.read(fd, min(2**20, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            out["storage_probe_read_ms"] = _ms(t)
        finally:
            os.close(fd)
        t = time.perf_counter()
        handle, name = tempfile.mkstemp(prefix=".storage_probe_", dir=write_dir)
        try:
            os.write(handle, b"\0" * WRITE_BYTES)
            os.fsync(handle)
        finally:
            os.close(handle)
            os.unlink(name)
        out["storage_probe_write_ms"] = _ms(t)
        out["storage_probe_scope"] = "data-{0}MiB-{1}-write-{2}KiB-fsync".format(
            READ_BYTES // 2**20,
            "uncached" if uncached else "maybe-cached",
            WRITE_BYTES // 2**10,
        )
        # Finding the install reads the tool's wrapper and lists /sw, so it is
        # inside the probe's time (storage_probe_s) but in neither software
        # figure, which time only the operations they name.
        if software is None and cmd:
            software = software_root(cmd)
        if software:
            try:
                _probe_software(software, out)
            except OSError as exc:
                out["storage_probe_error"] = "software tree: " + _why(exc)
    except OSError as exc:
        # Keep what was measured; say what failed.
        out["storage_probe_error"] = _why(exc)
    finally:
        out["storage_probe_s"] = round(time.perf_counter() - began, 4)
    # The limits as they are now (a test or a site may adjust either table).
    limits = dict(SLOW_MS, **SW_SLOW_MS)
    slow = [k for k, limit in limits.items() if out.get(k, 0.0) > limit]
    if slow:
        out["storage_probe_slow"] = slow
    return out


def measured(fields):
    """True when the probe produced all three data figures and reported no
    error (a failed software step is an error too). A probe given no
    software install is still complete."""
    return all(k in fields for k in SLOW_MS) and not fields.get("storage_probe_error")


def describe(fields):
    """One line for a log: the three times, and SLOW when any is over its limit."""
    if not all(k in fields for k in SLOW_MS):
        return "storage probe: not run ({0})".format(
            fields.get("storage_probe_error", "no data directory")
        )
    software = ""
    if "storage_probe_sw_meta_ms" in fields:
        software = "; software tree: metadata {0} ms, read {1} ms".format(
            fields.get("storage_probe_sw_meta_ms"),
            fields.get("storage_probe_sw_read_ms"),
        )
    if fields.get("storage_probe_error"):
        software += "; incomplete: {0}".format(fields["storage_probe_error"])
    return "storage probe: metadata {0} ms, read {1} ms, write {2} ms{3}{4}".format(
        fields.get("storage_probe_meta_ms"),
        fields.get("storage_probe_read_ms"),
        fields.get("storage_probe_write_ms"),
        software,
        " -- SLOW ({0}): this run's times may say more about the file system "
        "than the vignette; consider repeating it".format(
            ", ".join(fields["storage_probe_slow"])
        )
        if fields.get("storage_probe_slow")
        else "",
    )
