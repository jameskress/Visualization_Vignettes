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


def _ms(start):
    return round((time.perf_counter() - start) * 1000.0, 2)


def probe(data_dir, write_dir):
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
            out["storage_probe_error"] = "no {0} in {1}".format(PROBE_FILE, data_dir)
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
    except OSError as exc:
        # Keep what was measured; say what failed.
        out["storage_probe_error"] = "{0}: {1}".format(type(exc).__name__, exc)
    finally:
        out["storage_probe_s"] = round(time.perf_counter() - began, 4)
    slow = [k for k, limit in SLOW_MS.items() if out.get(k, 0.0) > limit]
    if slow:
        out["storage_probe_slow"] = slow
    return out


def measured(fields):
    """True when the probe produced all three figures."""
    return all(k in fields for k in SLOW_MS)


def describe(fields):
    """One line for a log: the three times, and SLOW when any is over its limit."""
    if not measured(fields):
        return "storage probe: not run ({0})".format(
            fields.get("storage_probe_error", "no data directory")
        )
    return "storage probe: metadata {0} ms, read {1} ms, write {2} ms{3}".format(
        fields.get("storage_probe_meta_ms"),
        fields.get("storage_probe_read_ms"),
        fields.get("storage_probe_write_ms"),
        " -- SLOW ({0}): this run's times may say more about the file system "
        "than the vignette; consider repeating it".format(
            ", ".join(fields["storage_probe_slow"])
        )
        if fields.get("storage_probe_slow")
        else "",
    )
