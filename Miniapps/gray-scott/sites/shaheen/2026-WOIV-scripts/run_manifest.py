#!/usr/bin/env python3
"""Write a run's manifest (run.json): what ran, from which files, how.

    run_manifest.py --out <run_dir>/run.json --run-id ID \
        --exe sim=/path/gray-scott --exe stage=/path/analysis-reader \
        [--script <job script>] [--generator <generate_experiments.py>] \
        [--settings <run_dir>/settings.json] [--settings <run_dir>/settings-stage.json] \
        [--sampler <node_sampler.sh>] [--preload <libdarshan.so>]

Run once per job, on the batch node, in the job's own environment, before
the run starts (the generator puts it beside the ldd capture). It only adds
a file: nothing the job does depends on it, and a failure is printed, never
fatal (exit 0 unless the arguments are wrong).

Why: the Paper 2 sweep's results were tied to their software by paths, and
paths were not enough. The mesh-index Ascent and its Conduit were swapped in
place behind symlinks on 29 Nov 2026 (CCE build -> GNU build -> rebuilt
against a patched Conduit), so three different libraries had one ldd path;
which one a run used had to be worked out afterwards from PROVENANCE.txt and
the run's start time. A manifest records for each program and each library
it resolves:

* the path ldd prints, the path it really is (symlinks resolved), its size,
  mtime and inode: a swap in place changes the real path or the inode even
  when the printed path stays;
* the build-provenance.json of the install it came from (the nearest one
  in its directory or a parent) and that file's sha256;
* sha256 of the programs themselves (two files; libraries are identified by
  real path + size + mtime + inode, which costs one stat each, where hashing
  the ParaView tree would read a gigabyte per job from Lustre);

and, for the run: the job script's and generator's sha256, the settings
files' sha256 and their catalyst_lib_path (resolved), the sampler and any
preloaded library, loaded modules, the environment variables that change
timings, and the Slurm job, node list and start time.

The stack fingerprint (stack.id) is a hash over the program hashes and the
(real path, size, mtime, inode) of every library outside the OS: two runs
with the same id loaded the same files.

Python 3.6 and the standard library: it runs under the compute node's
system python3, never the venv.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import socket
import subprocess
import sys

SCHEMA = 1
SYSTEM_PREFIXES = ("/lib", "/lib64", "/usr/")
ENV_KEYS = re.compile(
    r"^(SLURM_JOB_ID|SLURM_JOB_NODELIST|SLURM_JOB_NUM_NODES|SLURM_JOB_PARTITION|SLURM_JOB_QOS|"
    r"SLURM_JOB_ACCOUNT|SLURM_NTASKS|SLURM_ACCTG_FREQ|OMP_\w+|LP_NUM_THREADS|TBB_\w+|MALLOC_\w+|FI_\w+|CM_\w+|"
    r"MPICH_\w+|Sst_\w+|ADIOS2_\w+|GALLIUM_DRIVER|VTK_\w+|LD_PRELOAD|DXT_\w+|DARSHAN_\w+|"
    r"LOADEDMODULES|PE_ENV|CRAY_\w+_VERSION)$"
)


def sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
    except OSError as e:
        return "error: %s" % e.strerror
    return h.hexdigest()


def file_id(path, real=None):
    """Path as given, real path, size, mtime, inode (and device). `real`,
    when given, is the path already resolved, so identity and provenance are
    read from the same file even if a symlink changes in between."""
    out = {"path": path}
    try:
        real = real or os.path.realpath(path)
        st = os.stat(real)
    except OSError as e:
        out["error"] = e.strerror
        return out
    out.update(
        realpath=real,
        size=st.st_size,
        mtime=datetime.datetime.utcfromtimestamp(st.st_mtime).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        inode="%d:%d" % (st.st_dev, st.st_ino),
    )
    return out


_bp_cache = {}


def build_provenance(path, real=None):
    """Nearest build-provenance.json at or above the file's real directory,
    and above the directory as given (an install reached through a symlink
    can carry it on either side)."""
    candidates = []
    for start in (
        os.path.dirname(real or os.path.realpath(path)),
        os.path.dirname(path),
    ):
        d = start
        while d and d != "/":
            if d in _bp_cache:
                if _bp_cache[d]:
                    return _bp_cache[d]
                break
            p = os.path.join(d, "build-provenance.json")
            if os.path.isfile(p):
                found = {"path": p, "sha256": sha256(p)}
                try:
                    with open(p) as f:
                        data = json.load(f)
                except (OSError, ValueError):
                    data = None
                if isinstance(data, dict):
                    found["component"] = data.get("component")
                    found["source"] = data.get("source") or data.get("src")
                else:
                    found["error"] = "not a JSON object"
                _bp_cache[d] = found
                return found
            candidates.append(d)
            d = os.path.dirname(d)
    for d in candidates:
        _bp_cache.setdefault(d, None)
    return None


def ldd(program):
    try:
        text = subprocess.check_output(
            ["ldd", program],
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)
    return parse_ldd(text), None


def parse_ldd(text):
    """[(soname, resolved path or "not found")] from ldd's output."""
    libs = []
    for line in text.splitlines():
        if "=> not found" in line or line.strip().endswith("not found"):
            libs.append((line.split()[0], "not found"))
            continue
        m = re.match(r"\s*(\S+)\s+=>\s+(/\S+)", line)
        if m:
            libs.append((m.group(1), m.group(2)))
    return libs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--exe", action="append", default=[], help="name=path")
    ap.add_argument(
        "--strict", action="store_true", help=argparse.SUPPRESS
    )  # tests: let an unexpected error raise
    ap.add_argument("--script")
    ap.add_argument("--generator")
    ap.add_argument("--settings", action="append", default=[])
    ap.add_argument("--sampler")
    ap.add_argument("--preload", action="append", default=[])
    ap.add_argument(
        "--extra",
        action="append",
        default=[],
        help="key=value recorded under run.extra",
    )
    args = ap.parse_args(argv)
    for spec in args.exe:
        name, sep, path = spec.partition("=")
        if not (sep and name and path):
            ap.error("--exe wants name=path, got %r" % spec)
    try:
        return _write(args)
    except Exception as e:  # never fatal: the job must not stop for this
        if args.strict:
            raise
        print("run_manifest: failed: %r" % (e,), file=sys.stderr)
        return 0


def _write(args):
    m = {
        "schema": SCHEMA,
        "run_id": args.run_id,
        "written_utc": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": socket.gethostname(),
        "errors": [],
    }
    env = {k: v for k, v in os.environ.items() if ENV_KEYS.match(k)}
    m["slurm"] = {k: env.pop(k) for k in list(env) if k.startswith("SLURM_")}
    m["modules"] = (
        sorted((env.pop("LOADEDMODULES", "") or "").split(":"))
        if "LOADEDMODULES" in env
        else None
    )
    m["env"] = env
    m["programs"], libraries = {}, {}
    for spec in args.exe:
        name, _, path = spec.partition("=")
        info = file_id(path)
        info["sha256"] = sha256(path)
        libs, err = ldd(path)
        if err:
            m["errors"].append("ldd %s: %s" % (path, err))
        info["libraries"] = [soname for soname, _ in libs or []]
        for soname, target in libs or []:
            if target == "not found":
                m["errors"].append("%s: %s not found" % (name, soname))
                continue
            # One record per real file: resolved once, so its identity and its
            # provenance come from the same install; the paths ldd printed
            # for it are kept as aliases.
            target = os.path.normpath(target)
            real = os.path.realpath(target)
            if real not in libraries:
                lib = file_id(target, real)
                lib["soname"] = soname
                lib["aliases"] = []
                if not target.startswith(SYSTEM_PREFIXES):
                    bp = build_provenance(target, real)
                    if bp:
                        lib["build_provenance"] = bp
                libraries[real] = lib
            if target not in libraries[real]["aliases"]:
                libraries[real]["aliases"].append(target)
        m["programs"][name] = info
    m["libraries"] = sorted(
        libraries.values(), key=lambda d: d.get("realpath") or d["path"]
    )
    for lib in m["libraries"]:
        lib["aliases"].sort()
    m["files"] = {}
    for label, path in (
        ("script", args.script),
        ("generator", args.generator),
        ("sampler", args.sampler),
    ):
        if path:
            info = file_id(path)
            info["sha256"] = sha256(path)
            m["files"][label] = info
    for path in args.preload:
        info = file_id(path)
        info["sha256"] = sha256(path)
        m["files"].setdefault("preload", []).append(info)
    m["settings"] = []
    for path in args.settings:
        info = {"path": path, "sha256": sha256(path)}
        try:
            with open(path) as f:
                s = json.load(f)
            if not isinstance(s, dict):
                raise ValueError("not a JSON object")
            cat = s.get("catalyst_lib_path")
            if cat is not None and not isinstance(cat, str):
                m["errors"].append(
                    "settings %s: catalyst_lib_path is not a string: %r" % (path, cat)
                )
                cat = None
            if cat:
                info["catalyst_lib"] = file_id(cat)
                bp = build_provenance(os.path.join(cat, "x"))
                if bp:
                    info["catalyst_lib"]["build_provenance"] = bp
                # catalyst_lib_path is a directory; Catalyst loads
                # libcatalyst-<implementation>.so from it at run time, which
                # ldd of the programs never sees. Its identity goes into the
                # stack id (CodeRabbit on #258).
                impl = s.get("catalyst_implementation") or "paraview"
                if isinstance(impl, str):
                    info["catalyst_impl"] = file_id(
                        os.path.join(cat, "libcatalyst-%s.so" % impl)
                    )
            stage = s.get("catalyst_stage")
            if isinstance(stage, dict) and stage.get("sha256"):
                info["catalyst_stage_sha256"] = stage["sha256"]
        except (OSError, ValueError) as e:
            m["errors"].append("settings %s: %s" % (path, e))
        m["settings"].append(info)
    m["extra"] = dict(x.split("=", 1) for x in args.extra if "=" in x)
    # The common run keys under LLNL Adiak's names, so the catalog loads into
    # Thicket-style per-run metadata tables unchanged.
    sim = m["programs"].get("sim") or next(iter(m["programs"].values()), {})
    mpi = next(
        (
            d.get("realpath")
            for d in m["libraries"]
            if re.match(r"libmpi", d.get("soname", ""))
        ),
        None,
    )
    m["adiak"] = {
        "user": os.environ.get("USER"),
        "launchdate": m["written_utc"],
        "executable": sim.get("realpath"),
        "jobsize": m["slurm"].get("SLURM_NTASKS") or None,
        "numhosts": m["slurm"].get("SLURM_JOB_NUM_NODES"),
        "mpi_library": mpi,
        "jobid": m["slurm"].get("SLURM_JOB_ID"),
    }
    # The fingerprint: what was loaded, not what it was called.

    def total(t):  # None sorts first, everything else as text
        return tuple((v is not None, str(v)) for v in t)

    ident = {
        "programs": {k: v.get("sha256") for k, v in m["programs"].items()},
        "libraries": sorted(
            (
                (d.get("realpath"), d.get("size"), d.get("mtime"), d.get("inode"))
                for d in m["libraries"]
                if not (d.get("realpath") or "").startswith(SYSTEM_PREFIXES)
            ),
            key=total,
        ),
        "catalyst": sorted(
            (
                (
                    s["catalyst_lib"].get("realpath"),
                    s.get("catalyst_stage_sha256"),
                )
                + tuple(
                    (s.get("catalyst_impl") or {}).get(k)
                    for k in ("realpath", "size", "mtime", "inode")
                )
                for s in m["settings"]
                if s.get("catalyst_lib")
            ),
            key=total,
        ),
        "preload": sorted(
            (p.get("sha256") for p in m["files"].get("preload", [])),
            key=lambda v: (v is not None, str(v)),
        ),
        "modules": m["modules"],
    }
    m["stack"] = {
        "id": hashlib.sha256(
            json.dumps(ident, sort_keys=True, default=str).encode()
        ).hexdigest()[:16]
    }
    try:
        tmp = args.out + ".tmp"
        with open(tmp, "w") as f:
            json.dump(m, f, indent=1, sort_keys=True)
        os.replace(tmp, args.out)
    except OSError as e:
        print("run_manifest: cannot write %s: %s" % (args.out, e), file=sys.stderr)
        return 0
    if m["errors"]:
        print(
            "run_manifest: %d problem(s): %s"
            % (len(m["errors"]), "; ".join(m["errors"][:5])),
            file=sys.stderr,
        )
    print(
        "run_manifest: stack %s, %d libraries -> %s"
        % (m["stack"]["id"], len(m["libraries"]), args.out)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
