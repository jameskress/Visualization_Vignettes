#!/usr/bin/env python3
"""Which build made every library a run loads, and does one process mix them?

For each program (gray-scott, analysis-reader) this lists every shared
library the loader resolves (ldd, in the job's own environment), and for each
library it records

* the compiler that built it, read from the ELF ``.comment`` section (GCC
  writes ``GCC: (...) 13.3.1``, CCE writes ``Cray clang version 19.0.0``);
* the ``build-provenance.json`` of the build it came from (the nearest one in
  the library's directory or a parent; ``build-provenance.sh`` writes one into
  every install our build scripts make).

It then warns, loudly, when one process holds

* more than one OpenMP runtime (libgomp with libcraymp, libomp or libiomp5):
  two thread pools binding the same cores;
* more than one MPI library (libmpi_gnu_* with libmpi_cray, ...);
* libraries of ours (outside /usr, /lib and the vendor trees in /opt) built
  by more than one compiler family or GCC major version, or by a compiler
  other than --expect-compiler.

Why: the mesh-index Ascent the Paper 2 sweep used from 23 Nov 2026 was built
by CCE by accident (``module load PrgEnv-gnu`` failed against PrgEnv-cray
and the build went on). Every rank then held libgomp and libcraymp, and
libmpi_gnu_123 and libmpi_cray; inline Ascent volume runs spun for hours and
the other Ascent timings were skewed. ldd showed it in every run's
telemetry, and nothing read it (sites/shaheen/README.md, "Build provenance").

Python 3.6 or newer and no third-party modules: the job runs it with the
compute node's system python3 (3.6 on Shaheen III), never with the venv,
which breaks Catalyst inside a run.

    library_provenance.py --binaries gray-scott analysis-reader --json out.json
    library_provenance.py --ldd-file runs/<id>_tel_ldd.txt      # an old run
    library_provenance.py --scan <install> --expect-compiler gcc-13 --strict

Exit status: 0, or 1 with --strict when there is a warning (the generator
uses --strict on --bin-path), 2 on a usage error. Without --strict a warning
never stops a job; it is printed and recorded.
"""
import argparse
import datetime
import json
import os
import re
import socket
import struct
import subprocess
import sys

SCHEMA = 1
PROVENANCE_FILE = "build-provenance.json"

# Library names (the part before ".so") per runtime kind.
OPENMP = {
    "libgomp": "GNU libgomp",
    "libcraymp": "Cray CCE libcraymp",
    "libomp": "LLVM libomp",
    "libiomp5": "Intel libiomp5",
}
MPI_RE = re.compile(r"^libmpi(_[a-z]+(_\d+)?)?$")  # libmpi, libmpi_cray, libmpi_gnu_123
# Vendor and system trees: their libraries are not ours to have built, so
# they do not count for the compiler check (the OpenMP and MPI checks still
# see them: libcraymp itself lives in /opt/cray).
SYSTEM_PREFIXES = ("/lib", "/usr/", "/opt/", "/etc/")


def soname_stem(path):
    """libmpi_gnu_123.so.12 -> libmpi_gnu_123."""
    name = os.path.basename(path)
    return name.split(".so")[0]


def parse_ldd(text):
    """{program: [(soname, path or None)]} from ``== <program>`` + ldd output.

    The telemetry's ldd.txt and this script's own --binaries capture share
    the format. A library ldd cannot find has path None.
    """
    out = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("== "):
            current = line[3:].strip()
            out.setdefault(current, [])
            continue
        if current is None or not line:
            continue
        m = re.match(r"^(\S+)\s+=>\s+(\S+)", line)
        if m:
            path = None if m.group(2) == "not" else m.group(2)
            out[current].append((m.group(1), path))
            continue
        m = re.match(r"^(/\S+)\s+\(0x", line)  # the loader itself, by path
        if m:
            out[current].append((os.path.basename(m.group(1)), m.group(1)))
    return out


def run_ldd(binaries):
    """ldd output for each program, and the programs that could not be inspected.

    A program that is missing, or whose ldd fails or times out, is returned in
    the second list: check() turns each into a warning, so --strict refuses it
    instead of passing an empty library list.
    """
    chunks, failed = [], []
    for b in binaries:
        if not os.path.isfile(b):
            failed.append((b, "no such file"))
            chunks.append("== {}\nmissing\n".format(b))
            continue
        try:
            r = subprocess.run(
                ["ldd", b],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                timeout=120,
            )
            body = r.stdout
            # A static program (or the tests' stub scripts) has no shared
            # libraries to check: not an inspection failure.
            if r.returncode != 0 and "not a dynamic executable" not in body:
                failed.append(
                    (b, "ldd exit {}: {}".format(r.returncode, body.strip()[:200]))
                )
        except (OSError, subprocess.SubprocessError) as err:
            body = "ldd failed: {}\n".format(err)
            failed.append((b, "ldd failed: {}".format(err)))
        chunks.append("== {}\n{}".format(b, body))
    return "".join(chunks), failed


def elf_info(path):
    """(.comment strings, DT_NEEDED names) of an ELF file, or None if not ELF.

    Read directly, so the check needs neither readelf nor a Python module
    beyond the standard library.
    """
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if len(head) < 64 or head[:4] != b"\x7fELF":
                return None
            is64 = head[4] == 2
            end = "<" if head[5] == 1 else ">"
            if is64:
                shoff = struct.unpack(end + "Q", head[40:48])[0]
                shentsize, shnum, shstrndx = struct.unpack(end + "HHH", head[58:64])
            else:
                shoff = struct.unpack(end + "I", head[32:36])[0]
                shentsize, shnum, shstrndx = struct.unpack(end + "HHH", head[46:52])
            if shoff == 0 or shnum == 0 or shstrndx >= shnum:
                return [], []
            f.seek(shoff)
            table = f.read(shentsize * shnum)
            sections = []  # (name, type, offset, size, link)
            for i in range(shnum):
                ent = table[i * shentsize : (i + 1) * shentsize]
                if is64:
                    name, typ, _, _, off, size, link = struct.unpack(
                        end + "IIQQQQI", ent[:44]
                    )
                else:
                    name, typ, _, _, off, size, link = struct.unpack(
                        end + "IIIIIII", ent[:28]
                    )
                sections.append((name, typ, off, size, link))

            def read(off, size):
                f.seek(off)
                return f.read(size)

            names = read(sections[shstrndx][2], sections[shstrndx][3])
            comments, needed = [], []
            for name, typ, off, size, link in sections:
                label = names[name : names.find(b"\0", name)]
                if label == b".comment":
                    comments = [
                        s.decode("utf-8", "replace")
                        for s in read(off, size).split(b"\0")
                        if s
                    ]
                elif typ == 6 and link < len(sections):  # SHT_DYNAMIC
                    strtab = read(sections[link][2], sections[link][3])
                    dyn = read(off, size)
                    fmt, step = (end + "qQ", 16) if is64 else (end + "iI", 8)
                    for i in range(0, len(dyn) - step + 1, step):
                        tag, val = struct.unpack(fmt, dyn[i : i + step])
                        if tag == 0:  # DT_NULL
                            break
                        if tag == 1:  # DT_NEEDED
                            needed.append(
                                strtab[val : strtab.find(b"\0", val)].decode(
                                    "utf-8", "replace"
                                )
                            )
            return comments, needed
    except (OSError, struct.error, IndexError, ValueError):
        return None


def elf_comment(path):
    """The strings in an ELF file's .comment section, or None if not ELF."""
    info = elf_info(path)
    return None if info is None else info[0]


def compiler_of(comments):
    """'cce 19.0.0', 'gcc 13.3.1', 'clang 17.0.6' or None, from .comment strings.

    A CCE library also carries GCC strings (from the system's crt objects),
    and a GCC one may carry an older GCC's, so: any Cray string means CCE;
    otherwise the newest GCC version listed.
    """
    if not comments:
        return None
    for c in comments:
        m = re.search(r"Cray clang version (\d+(\.\d+)*)", c)
        if m:
            return "cce " + m.group(1)
    for c in comments:
        m = re.search(r"Cray C\S* : Version (\d+(\.\d+)*)", c)  # classic CCE
        if m:
            return "cce " + m.group(1)
    gcc = []
    for c in comments:
        m = re.search(r"GCC: \([^)]*\) (\d+)\.(\d+)\.(\d+)", c)
        if m:
            gcc.append(tuple(int(x) for x in m.groups()))
    if gcc:
        return "gcc " + ".".join(str(x) for x in max(gcc))
    for c in comments:
        m = re.search(r"clang version (\d+(\.\d+)*)", c)
        if m:
            return "clang " + m.group(1)
    return None


def family(compiler):
    """'gcc 13.3.1' -> 'gcc-13'; 'cce 19.0.0' -> 'cce-19'."""
    if not compiler:
        return None
    name, version = compiler.split(" ", 1)
    return "{}-{}".format(name, version.split(".")[0])


_PROV_CACHE = {}


def find_provenance(path):
    """The nearest build-provenance.json above a library (as given, then real).

    Directories already searched are remembered, found or not, so a program's
    hundred libraries in a few install trees cost a few stat calls each.
    """
    for p in (path, os.path.realpath(path)):
        d = os.path.dirname(p)
        seen = []
        found = None
        for _ in range(8):
            if d in _PROV_CACHE:
                found = _PROV_CACHE[d]
                break
            seen.append(d)
            cand = os.path.join(d, PROVENANCE_FILE)
            if os.path.isfile(cand):
                found = cand
                break
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
        for s in seen:
            _PROV_CACHE[s] = found
        if found:
            return found
    return None


def is_ours(path):
    return not path.startswith(SYSTEM_PREFIXES)


def check(programs, expect=None, failed=()):
    """The report: per program, its libraries, runtimes and warnings.

    failed: (program, reason) pairs that could not be inspected (run_ldd);
    each is a warning.
    """
    report = {
        "schema": SCHEMA,
        "checked_utc": datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "host": socket.gethostname(),
        "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
        "expect_compiler": expect,
        "programs": {},
        "provenance_files": {},
        "warnings": [],
    }
    for program, reason in failed:
        report["warnings"].append(
            "{}: could not be inspected ({}); its libraries are unchecked".format(
                program, reason
            )
        )
    for program, libs in programs.items():
        entries, openmp, mpi, fams, missing, unprovenanced = (
            [],
            set(),
            set(),
            {},
            [],
            [],
        )
        for soname, path in libs:
            stem = soname_stem(path or soname)
            entry = {"soname": soname, "path": path}
            if stem in OPENMP:
                openmp.add(stem)
            if MPI_RE.match(stem):
                mpi.add(stem)
            if path is None:
                missing.append(soname)
                entries.append(entry)
                continue
            comp = compiler_of(elf_comment(path))
            entry["compiler"] = comp
            if is_ours(path):
                prov = find_provenance(path)
                entry["provenance"] = prov
                if prov:
                    if prov not in report["provenance_files"]:
                        try:
                            with open(prov) as f:
                                report["provenance_files"][prov] = json.load(f)
                        except (OSError, ValueError) as err:
                            report["provenance_files"][prov] = {"error": str(err)}
                else:
                    unprovenanced.append(path)
                fam = family(comp)
                if fam:
                    fams.setdefault(fam, []).append(path)
            entries.append(entry)
        warnings = []
        if len(openmp) > 1:
            warnings.append(
                "{} loads {} OpenMP runtimes: {}".format(
                    program, len(openmp), ", ".join(OPENMP[o] for o in sorted(openmp))
                )
            )
        if len(mpi) > 1:
            warnings.append(
                "{} loads {} MPI libraries: {}".format(
                    program, len(mpi), ", ".join(sorted(mpi))
                )
            )
        if len(fams) > 1:
            warnings.append(
                "{} loads libraries of ours built by {} compilers: {}".format(
                    program,
                    len(fams),
                    "; ".join(
                        "{} ({} libraries, e.g. {})".format(f, len(p), p[0])
                        for f, p in sorted(fams.items())
                    ),
                )
            )
        if expect:
            other = {f: p for f, p in fams.items() if f != expect}
            for f, p in sorted(other.items()):
                warnings.append(
                    "{}: {} libraries of ours built by {}, not {} (e.g. {})".format(
                        program, len(p), f, expect, p[0]
                    )
                )
        if missing:
            warnings.append(
                "{}: ldd cannot find {}".format(program, ", ".join(sorted(missing)))
            )
        report["programs"][program] = {
            "libraries": entries,
            "openmp_runtimes": sorted(openmp),
            "mpi_libraries": sorted(mpi),
            "compilers": {f: len(p) for f, p in sorted(fams.items())},
            "without_provenance": len(unprovenanced),
            "warnings": warnings,
        }
        report["warnings"].extend(warnings)
    return report


# The OpenMP runtime and MPI library each Cray programming environment's
# compiler links: an install built for one must need neither of the other's.
RUNTIMES = {
    "gcc": ("libgomp", "libmpi_gnu"),
    "cce": ("libcraymp", "libmpi_cray"),
}


def scan(root, expect, allow=None):
    """Check every ELF file an install holds: compiler and runtimes.

    For a build script, after it installs (build-provenance.sh, bp_check_install).
    An error is an object built by another of the programming environment's
    compilers (CCE or another GCC major than ``expect``), or one that needs
    the other environment's OpenMP runtime or MPI library. Objects from
    other compilers (a prebuilt tool a superbuild downloads, built by clang)
    are listed as notes, not errors, and so are files matching ``allow``
    (a regular expression), for prebuilt binaries a build downloads: the
    ParaView superbuild installs ISPC and uv as built by their projects
    (GCC 7 and 10, and libispcrt needs LLVM's libomp).
    """
    allowed = re.compile(allow) if allow else None
    want = expect.split("-")[0]
    omp_ok, mpi_ok = RUNTIMES.get(want, (None, None))
    errors, notes, counts, n = [], [], {}, 0
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x != ".debug"]
        for name in files:
            path = os.path.join(d, name)
            if os.path.islink(path) or name.endswith((".debug", ".a", ".o")):
                continue
            if ".so" not in name and not os.access(path, os.X_OK):
                continue
            info = elf_info(path)
            if info is None:
                continue
            n += 1
            comments, needed = info
            problems = errors
            if allowed and allowed.search(path):
                problems = notes
            fam = family(compiler_of(comments))
            if fam:
                counts[fam] = counts.get(fam, 0) + 1
                if fam != expect:
                    if fam.split("-")[0] in RUNTIMES:
                        problems.append(
                            "{}: built by {}, not {}".format(path, fam, expect)
                        )
                    else:
                        notes.append("{}: built by {}".format(path, fam))
            for lib in needed:
                stem = soname_stem(lib)
                if stem in OPENMP and omp_ok and stem != omp_ok:
                    problems.append(
                        "{}: needs {} ({}), not {}".format(
                            path, lib, OPENMP[stem], omp_ok
                        )
                    )
                if (
                    MPI_RE.match(stem)
                    and mpi_ok
                    and stem.startswith(("libmpi_cray", "libmpi_gnu"))
                    and not stem.startswith(mpi_ok)
                ):
                    problems.append("{}: needs {}, not {}*".format(path, lib, mpi_ok))
    return {
        "schema": SCHEMA,
        "root": os.path.abspath(root),
        "expect_compiler": expect,
        "allow": allow,
        "elf_files": n,
        "compilers": counts,
        "warnings": errors,
        "notes": notes,
    }


def print_scan(report, out=sys.stdout):
    out.write(
        "install check: {}: {} ELF files; compilers {}\n".format(
            report["root"],
            report["elf_files"],
            ", ".join(
                "{} x{}".format(f, c) for f, c in sorted(report["compilers"].items())
            )
            or "none",
        )
    )
    for note in report["notes"][:10]:
        out.write("note: " + note + "\n")
    if report["warnings"]:
        out.write("!" * 78 + "\n")
        out.write(
            "ERROR: BUILD PROVENANCE: {} objects not built for {} (first 20):\n".format(
                len(report["warnings"]), report["expect_compiler"]
            )
        )
        for w in report["warnings"][:20]:
            out.write("ERROR: BUILD PROVENANCE: " + w + "\n")
        out.write("!" * 78 + "\n")


def print_report(report, out=sys.stdout):
    for program, r in report["programs"].items():
        out.write(
            "library provenance: {}: {} libraries; OpenMP {}; MPI {}; our compilers {}; "
            "{} of ours without {}\n".format(
                program,
                len(r["libraries"]),
                "+".join(r["openmp_runtimes"]) or "none",
                "+".join(r["mpi_libraries"]) or "none",
                ", ".join("{} x{}".format(f, n) for f, n in r["compilers"].items())
                or "none",
                r["without_provenance"],
                PROVENANCE_FILE,
            )
        )
    if report["warnings"]:
        bar = "!" * 78 + "\n"
        out.write(bar)
        out.write("WARNING: BUILD PROVENANCE: this run mixes builds in one process.\n")
        for w in report["warnings"]:
            out.write("WARNING: BUILD PROVENANCE: " + w + "\n")
        out.write(
            "Its timings are not comparable with a clean build's, and it may hang\n"
            '(sites/shaheen/README.md, "Build provenance").\n'
        )
        out.write(bar)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--binaries", nargs="+", help="programs to run ldd on")
    src.add_argument("--ldd-file", help="an ldd capture (telemetry ldd.txt)")
    src.add_argument(
        "--scan", metavar="DIR", help="check every ELF file under an install instead"
    )
    ap.add_argument("--json", help="write the report here")
    ap.add_argument(
        "--expect-compiler",
        help="compiler family our libraries must come from, e.g. gcc-13",
    )
    ap.add_argument(
        "--allow",
        metavar="REGEX",
        help="--scan: files to note rather than refuse (prebuilt downloads)",
    )
    ap.add_argument(
        "--strict", action="store_true", help="exit 1 when there is a warning"
    )
    args = ap.parse_args(argv)
    if args.scan:
        if not args.expect_compiler:
            ap.error("--scan needs --expect-compiler")
        report = scan(args.scan, args.expect_compiler, args.allow)
        print_scan(report)
        if args.json:
            write_json(report, args.json)
        return 1 if (args.strict and report["warnings"]) else 0
    failed = []
    if args.ldd_file:
        with open(args.ldd_file) as f:
            text = f.read()
    else:
        text, failed = run_ldd(args.binaries)
    report = check(parse_ldd(text), args.expect_compiler, failed)
    if args.ldd_file:
        report["ldd_file"] = os.path.abspath(args.ldd_file)
    print_report(report)
    if args.json:
        write_json(report, args.json)
    return 1 if (args.strict and report["warnings"]) else 0


def write_json(report, path):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(report, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


if __name__ == "__main__":
    sys.exit(main())
