#!/usr/bin/env python3
"""PVTI parallel read check (#181): the files read the same on any rank count.

The miniapp writes one .pvti on --writers ranks; pvbatch then reads it on
each of --readers rank counts and must get what one reader gets.

Why a separate test: tests/render reads the .pvti in serial pvpython, and a
serial reader takes every piece as written. A parallel reader does not.
ParaView's .pvti reader ignores the writer's pieces and splits the whole
extent across its own ranks, so anything in the files that depends on the
writer's decomposition is wrong on a reader with a different one. Before
#181 the pieces overlapped by one cell layer that was flagged vtkGhostType
in the higher piece only; on 4 pvbatch ranks that layer landed only on a
rank where it was a ghost and was dropped, leaving a seam in 0.68% of the
pixels at L = 64, while 1 and 2 readers matched in situ.

    pvti_parallel_read.py --exe build/gray-scott --pvbatch .../pvbatch --workdir ...

Per reader rank count, pvbatch records:
  volume    IntegrateVariables on the reader output; must be (L * 0.1)^3,
            so a missing or doubled cell layer fails
  v         the integral of v over that volume
  area      the area of the contour v = 0.15 of the reader output
  images    the volume and contour views of tests/render (same camera and
            colour ranges), the contour behind GhostCells

Pass when every reader rank count matches one reader: volume and the v
integral to 1e-9 relative, area to 1e-6, and at most --max-fraction of
pixels (default 0.1%) off by more than --tolerance (24 of 255).
"""
import argparse
import json
import math
import os
import shlex
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "render"))
import render_check as rc  # noqa: E402  (shared views, launch and compare)

STEP = rc.STEP
SPACING = 0.1  # mesh_blueprint.h kSpacing

READ_SCRIPT = r"""
import json, sys
from paraview.simple import *
from paraview import servermanager as sm
%(views)s
path, out = sys.argv[1], sys.argv[2]
r = OpenDataFile(path)
# The integrals use the reader output as it comes: each rank's cells are
# its own, so the sums do not depend on how the reader split the extent.
iv = sm.Fetch(IntegrateVariables(Input=r))
ia = sm.Fetch(IntegrateVariables(Input=Contour(Input=r, ContourBy=["POINTS", "v"],
                                               Isosurfaces=[0.15])))
def first(arrays, name):
    a = arrays.GetArray(name)
    return None if a is None else a.GetValue(0)
from paraview.modules.vtkRemotingCore import vtkProcessModule
# A pvbatch without MPI, or launched by another MPI's mpiexec, starts N
# one-rank copies that each read everything and match one reader.
ranks = vtkProcessModule.GetProcessModule().GetNumberOfLocalPartitions()
res = dict(volume=first(iv.GetCellData(), "Volume"), v=first(iv.GetPointData(), "v"),
           area=first(ia.GetCellData(), "Area"), ranks=ranks)
with open(out + "/metrics.json", "w") as f:
    json.dump(res, f)
view, vd, cd = setup(r, GhostCells(Input=r))
save(view, vd, cd, out + "/")
"""


def mpi_cmd(args, n):
    cmd = (
        [args.mpiexec, args.mpiexec_numproc_flag or "-np", str(n)]
        + args.mpiexec_preflag
        + shlex.split(args.mpiexec_preflags)
    )
    if rc.is_open_mpi(args.mpiexec):
        cmd += ["-x", "VTK_DEFAULT_OPENGL_WINDOW", "-x", "OMP_NUM_THREADS"]
    return cmd


def write_files(args, env):
    d = Path(args.workdir) / f"w{args.writers}"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    s = json.loads(
        (HERE.parent.parent / "configs/miniapp-settings/settings-none.json").read_text()
    )
    s.update(
        L=args.L,
        steps=STEP + 1,
        plotgap=STEP,
        perf_dir="perf",
        checkpoint=False,
        output_type="pvti",
        output_file_name="pr-%04ts.vti",
    )
    (d / "settings.json").write_text(json.dumps(s, indent=1))
    code, out = rc.run_group(
        mpi_cmd(args, args.writers) + [args.exe, "--settings-file=settings.json"],
        d,
        env,
        1200,
    )
    (d / "run.log").write_text(out)
    if code != 0:
        sys.exit(
            f"miniapp on {args.writers} ranks failed or timed out (see {d}/run.log)"
        )
    f = d / f"pr-{STEP:04d}.pvti"
    if not f.exists():
        sys.exit(f"no {f.name} written (see {d}/run.log)")
    # One piece per writer rank. mpiexec starting independent one-rank
    # copies would still write a (one-piece) .pvti and every reader count
    # would match it, so the writer layout must be checked here too.
    pieces = piece_count(f)
    if pieces != args.writers:
        sys.exit(
            f"{f.name} holds {pieces} piece(s), not {args.writers}: the miniapp "
            f"did not run as one {args.writers}-rank job (see {d}/run.log)"
        )
    return d, f


def piece_count(pvti):
    """The number of <Piece> entries in a .pvti, or None if it does not parse."""
    try:
        root = ET.parse(pvti).getroot()
    except (ET.ParseError, OSError):
        return None
    return sum(1 for _ in root.iter("Piece"))


def read_files(args, env, d, pvti, n):
    o = d / f"read_np{n}"
    shutil.rmtree(o, ignore_errors=True)
    o.mkdir()
    script = d / "read.py"
    script.write_text(READ_SCRIPT % {"views": rc.PARAVIEW_VIEWS})
    code, out = rc.run_group(
        mpi_cmd(args, n) + [args.pvbatch, str(script), str(pvti), str(o)],
        d,
        env,
        900,
    )
    (o / "read.log").write_text(out)
    if code != 0 or not (o / "metrics.json").exists():
        sys.exit(f"pvbatch on {n} ranks failed or timed out (see {o}/read.log)")
    m = json.loads((o / "metrics.json").read_text())
    if m.get("ranks") != n:
        sys.exit(
            f"pvbatch launched for {n} ranks ran as {m.get('ranks')}: check that "
            f"pvbatch is built with the MPI of {args.mpiexec} (see {o}/read.log)"
        )
    return o, m


def rel(a, b):
    if a is None or b is None or not (math.isfinite(a) and math.isfinite(b)):
        return float("inf")
    return abs(a - b) / max(abs(b), 1e-300)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--exe", required=True)
    ap.add_argument("--pvbatch", required=True)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--writers", type=int, default=4)
    ap.add_argument("--readers", type=int, nargs="+", default=[2, 3, 4])
    ap.add_argument("--L", type=int, default=64)
    ap.add_argument("--mpiexec", default="mpirun")
    ap.add_argument("--mpiexec-preflags", default="--oversubscribe")
    ap.add_argument("--mpiexec-numproc-flag", default="-np")
    ap.add_argument("--mpiexec-preflag", action="append", default=[])
    ap.add_argument("--tolerance", type=int, default=24)
    ap.add_argument("--max-fraction", type=float, default=0.001)
    args = ap.parse_args()
    for name in ("exe", "pvbatch", "workdir"):
        v = getattr(args, name)
        if name != "pvbatch" or "/" in v:
            setattr(args, name, os.path.abspath(v))
    env = rc.headless_env()
    d, pvti = write_files(args, env)
    o1, m1 = read_files(args, env, d, pvti, 1)
    expected = (args.L * SPACING) ** 3
    ok = True
    vol_err = rel(m1["volume"], expected)
    bad = vol_err > 1e-9
    print(
        f"{'FAIL ' if bad else ''}np1 volume {m1['volume']} "
        f"(expected {expected:.6f}, rel. error {vol_err:.1e})"
    )
    ok &= not bad
    for n in args.readers:
        on, mn = read_files(args, env, d, pvti, n)
        for key, tol in (("volume", 1e-9), ("v", 1e-9), ("area", 1e-6)):
            e = rel(mn[key], m1[key])
            bad = e > tol
            print(
                f"{'FAIL ' if bad else ''}np{n} vs np1 {key}: {mn[key]} vs {m1[key]} "
                f"(rel. difference {e:.1e}, limit {tol:.0e})"
            )
            ok &= not bad
        for v in rc.VIEWS["pvti"]:
            frac, mx, filled = rc.compare(
                o1 / f"{v}.png", on / f"{v}.png", args.tolerance
            )
            bad = frac > args.max_fraction or filled < 0.05
            print(
                f"{'FAIL ' if bad else ''}np{n} vs np1 {v}: {100 * frac:.3f}% of pixels "
                f"differ by more than {args.tolerance}/255 (max {mx}); "
                f"image {100 * filled:.0f}% covered"
            )
            ok &= not bad
    print(f"writers {args.writers}, L {args.L}: {'PASSED' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
