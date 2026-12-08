#
# Visualization Vignettes
#
# make_read_your_data.py -- the three "your own data" files ex13 reads
#
# WHAT THIS WRITES
#
#   ex13_pvReadYourData and ex13_visitReadYourData each read three files that
#   look like what a simulation or a script of your own writes:
#
#     temperature.raw   raw binary: float32, little-endian, no header at all.
#                       40 x 30 x 20 values, x varying fastest.
#     pressure.npy      a NumPy array saved with numpy.save: float64, shape
#                       (20, 30, 40), which is (nz, ny, nx) in C order, so x
#                       again varies fastest. The same grid as temperature.
#     particles.csv     points: a header line "x,y,z,mass", then 400 rows.
#
#   None of these files says where its values sit in space. The raw file does
#   not even say how many values there are or what type they are. That is
#   the lesson: you have to tell the reader, and the numbers to tell it are
#   in GRID below and in the manifest this script writes next to the files.
#
# WHY PURE PYTHON
#
#   VisIt's own Python has no NumPy (3.5.0 Linux binary, checked 6 Dec 2026),
#   and both vignettes must read identical bytes. So the files are written
#   with the standard library only: struct for binary, and the .npy format
#   (version 1.0, a short text header and then the raw values) by hand. With
#   NumPy you would write the same files with
#
#       temperature.astype("<f4").tofile("temperature.raw")
#       numpy.save("pressure.npy", pressure)     # pressure.shape == (nz, ny, nx)
#
# RUNNING IT
#
#   The vignettes call write_files() themselves into their output directory,
#   so nothing has to be prepared. To look at the files on their own:
#
#       python3 data/make_read_your_data.py /tmp/ex13_files
#
# Author: James Kress, <james@jameskress.com>
#
import json
import math
import os
import struct
import sys

# The grid both array files share. Unequal spacing on purpose: a reader told
# the wrong spacing, or the axes in the wrong order, gives a box of the wrong
# shape, and the vignettes check the bounds.
GRID = {
    "dimensions": [40, 30, 20],  # nx, ny, nz: points along x, y, z
    "spacing": [0.25, 0.5, 1.0],
    "origin": [-5.0, -7.5, -10.0],
}

PARTICLE_COUNT = 400

FILES = {
    "raw": "temperature.raw",
    "npy": "pressure.npy",
    "csv": "particles.csv",
    "manifest": "read_your_data_manifest.json",
}


def grid_bounds(grid=GRID):
    """[xmin, xmax, ymin, ymax, zmin, zmax] of the grid's points."""
    bounds = []
    for axis in range(3):
        low = grid["origin"][axis]
        high = low + grid["spacing"][axis] * (grid["dimensions"][axis] - 1)
        bounds.extend([low, high])
    return bounds


def _points(grid=GRID):
    """Yield (x, y, z) for every grid point, x fastest, then y, then z."""
    nx, ny, nz = grid["dimensions"]
    ox, oy, oz = grid["origin"]
    dx, dy, dz = grid["spacing"]
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                yield ox + i * dx, oy + j * dy, oz + k * dz


def temperature(x, y, z):
    """Two warm blobs in a cool box, peak near 100."""
    hot = math.exp(-((x - 2.0) ** 2 + (y + 2.0) ** 2 + (z - 3.0) ** 2) / 8.0)
    warm = math.exp(-((x + 2.5) ** 2 + (y - 3.0) ** 2 + (z + 4.0) ** 2) / 12.0)
    return 20.0 + 80.0 * hot + 50.0 * warm


def pressure(x, y, z):
    """Smooth waves that change along every axis."""
    return 101.3 + math.sin(x) * math.cos(0.5 * y) + 0.05 * z


def _float32(value):
    """value rounded to the float32 the raw file actually holds."""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def npy_header(descr, shape):
    """The bytes numpy.save writes before the values (format version 1.0)."""
    text = "{{'descr': '{0}', 'fortran_order': False, 'shape': ({1}), }}".format(
        descr, "".join("{0}, ".format(n) for n in shape).rstrip(" ")
    )
    # Magic, version, a 2-byte length, then the text padded with spaces and a
    # newline so the values start on a 64-byte boundary.
    preamble = 10
    total = preamble + len(text) + 1
    text += " " * ((64 - total % 64) % 64) + "\n"
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(text)) + text.encode("latin1")


def npy_data_offset(path):
    """Where the values start in a .npy file, in bytes.

    A .npy file is a short header and then the raw values, so any reader that
    can skip a fixed number of bytes can read one: VisIt's BOV header takes it
    as BYTE_OFFSET. Versions 1.0 store the header length in 2 bytes, 2.0 and
    3.0 in 4.
    """
    with open(path, "rb") as handle:
        head = handle.read(12)
    if head[:6] != b"\x93NUMPY":
        raise ValueError("{0} is not a .npy file".format(path))
    if head[6] == 1:
        return 10 + struct.unpack("<H", head[8:10])[0]
    return 12 + struct.unpack("<I", head[8:12])[0]


def _lcg(seed):
    """A tiny repeatable random sequence in [0, 1), the same on every Python."""
    state = seed
    while True:
        state = (1103515245 * state + 12345) % 2147483648
        yield state / 2147483648.0


def particles(count=PARTICLE_COUNT):
    """Points in a spherical shell around the grid's centre, with a mass."""
    rand = _lcg(13)
    rows = []
    for _ in range(count):
        theta = 2.0 * math.pi * next(rand)
        cos_phi = 2.0 * next(rand) - 1.0
        radius = 3.0 + 1.5 * next(rand)
        sin_phi = math.sqrt(1.0 - cos_phi * cos_phi)
        x = radius * sin_phi * math.cos(theta)
        y = radius * sin_phi * math.sin(theta)
        z = radius * cos_phi
        mass = 0.5 + 2.0 * next(rand)
        # Six decimals in the file; the manifest's numbers come from the same
        # rounded values, so what is read back can be compared exactly.
        rows.append(tuple(round(v, 6) for v in (x, y, z, mass)))
    return rows


def write_files(out_dir):
    """Write the three files and a manifest into out_dir. Returns the manifest."""
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)

    temps = [_float32(temperature(*p)) for p in _points()]
    with open(os.path.join(out_dir, FILES["raw"]), "wb") as handle:
        handle.write(struct.pack("<{0}f".format(len(temps)), *temps))

    nx, ny, nz = GRID["dimensions"]
    press = [pressure(*p) for p in _points()]
    with open(os.path.join(out_dir, FILES["npy"]), "wb") as handle:
        handle.write(npy_header("<f8", (nz, ny, nx)))
        handle.write(struct.pack("<{0}d".format(len(press)), *press))

    rows = particles()
    with open(os.path.join(out_dir, FILES["csv"]), "w") as handle:
        handle.write("x,y,z,mass\n")
        for row in rows:
            handle.write("{0:.6f},{1:.6f},{2:.6f},{3:.6f}\n".format(*row))

    xs, ys, zs, masses = zip(*rows)
    manifest = {
        "grid": GRID,
        "grid_bounds": grid_bounds(),
        "files": {
            "raw": {
                "path": FILES["raw"],
                "array": "temperature",
                "type": "float32",
                "byte_order": "little",
                "range": [min(temps), max(temps)],
            },
            "npy": {
                "path": FILES["npy"],
                "array": "pressure",
                "type": "float64",
                "shape": [nz, ny, nx],
                "data_offset": npy_data_offset(os.path.join(out_dir, FILES["npy"])),
                "range": [min(press), max(press)],
            },
            "csv": {
                "path": FILES["csv"],
                "array": "mass",
                "points": len(rows),
                "bounds": [min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)],
                "range": [min(masses), max(masses)],
            },
        },
    }
    with open(os.path.join(out_dir, FILES["manifest"]), "w") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
    return manifest


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "read_your_data"
    written = write_files(target)
    print("wrote {0} files to {1}".format(len(written["files"]), target))
