#!/usr/bin/env python3
"""Time the file systems a Paper 2 job uses, at its start and end (#254).

    job_storage_probe.py --out $TEL/storage_start.json --repo REPO \
        --write-dir $OUTPUT_DIR [--software INSTALL]

The same probe the regression suite takes before each vignette
(Testing/storage_probe.py): stat and open of the repository's data/noise.silo
plus a 4 MiB uncached read of it (the repository sits on /scratch beside the
runs), a 64 KiB write with fsync in the run directory, and, with --software,
a listing and an uncached read in the install the run loads (ParaView's).

Why: inline Catalyst writes its PNGs to /scratch inside the timed execute,
and the 2 Dec 2026 05:53-06:24 UTC reruns measured 2-4x slower than the
same runs' earlier attempts with nothing in their records to say the file
system was slow then. A probe at the start and the end of the job brackets
the run. It takes milliseconds on a healthy file system.

The node's system python3 (3.6), standard library only. Never fatal: it
always exits 0, and a probe that could not run says why in the JSON.
"""
import argparse
import datetime
import json
import os
import socket
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--write-dir", required=True)
    ap.add_argument("--software")
    args = ap.parse_args(argv)
    record = {
        "when_utc": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": socket.gethostname(),
        "write_dir": args.write_dir,
        "software": args.software,
    }
    try:
        sys.path.insert(0, os.path.join(args.repo, "Testing"))
        import storage_probe

        record.update(
            storage_probe.probe(
                os.path.join(args.repo, "data"),
                args.write_dir,
                software=args.software or None,
            )
        )
    except Exception as e:  # never stop the job for this
        record["storage_probe_error"] = "%s: %s" % (type(e).__name__, e)
    try:
        tmp = args.out + ".tmp"
        with open(tmp, "w") as f:
            json.dump(record, f, indent=1, sort_keys=True)
        os.replace(tmp, args.out)
    except OSError as e:
        print("storage probe: cannot write %s: %s" % (args.out, e), file=sys.stderr)
    print(
        "storage probe: meta %s ms, read %s ms, write %s ms, software %s / %s ms%s"
        % (
            record.get("storage_probe_meta_ms"),
            record.get("storage_probe_read_ms"),
            record.get("storage_probe_write_ms"),
            record.get("storage_probe_sw_meta_ms"),
            record.get("storage_probe_sw_read_ms"),
            " SLOW " + ",".join(record["storage_probe_slow"])
            if record.get("storage_probe_slow")
            else "",
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
