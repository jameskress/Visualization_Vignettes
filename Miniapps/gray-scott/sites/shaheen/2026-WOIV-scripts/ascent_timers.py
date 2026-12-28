#!/usr/bin/env python3
"""Ascent's image write time per step, apart from the render.

Ascent encodes and saves an image inside the filter that renders it, so its
own timings cannot tell the two apart. An Ascent built with
patches/ascent-0.9.6-image-times.patch appends one line per saved image to the
file named by ASCENT_IMAGE_TIMES (generate_experiments.py sets it):

  <encode seconds> <file write seconds> <bytes> <file name>

This script turns that file into one row per step:

  step         Ascent's cycle, from the image's name
  ranks        ranks that saved an image: 1, or 0 if the step is not timed
  png_write    encode and file write together, the same scope as png_write in
               <id>_catalyst.csv ("Save captured image"); _mean and _max are
               over ranks, as there, so equal here. Ascent's encode also
               converts the image to 8 bits and flips it, which Catalyst does
               before its scope starts (about 6% of an encode at 2048x2048)
  images       images of the step (an image saved twice counts twice)
  png_encode   the encode part of png_write
  png_file     the file write part of png_write
  png_bytes    bytes written

Several images in a step are summed. A step is timed only if every image it
left on disk is: otherwise its numbers are empty (null), never 0. That is the
case for all steps of an Ascent without the patch, which leaves the file empty,
for steps with images from Devil Ray's extracts (dray_pseudocolor, dray_3slice,
dray_volume), which the patch does not time, and for steps with an image whose
size on disk is not the one logged: Ascent's PNG library does not report a
write that failed (a full disk or quota).

IMAGE_DIR is read as it is: images an earlier job of the run left there, for
steps this one never reached, give rows without times.

usage: ascent_timers.py IMAGE_TIMES_FILE IMAGE_DIR OUTPUT_CSV
"""
import csv
import os
import re
import sys

COLUMNS = [
    "step",
    "ranks",
    "png_write_mean",
    "png_write_max",
    "images",
    "png_encode",
    "png_file",
    "png_bytes",
]
# Ascent writes the cycle with at least six digits: <prefix>_000100.png.
# Rover adds the energy group after it: <prefix>_000100_0.png.
STEP = re.compile(r"_(\d{6,})(?:_\d{1,5})?\.png$")


def step_of(name):
    """The step an image belongs to, or None if its name has none."""
    m = STEP.search(name)
    return int(m.group(1)) if m else None


def read_times(path):
    """[(encode_s, file_s, bytes, basename)]; empty without the file. A line
    cut short (a killed run) is skipped: its image then counts as untimed."""
    times = []
    if not os.path.exists(path):
        return times
    with open(path, errors="replace") as f:
        for line in f:
            part = line.rstrip("\n").split(" ", 3)
            try:
                encode, save, size = float(part[0]), float(part[1]), int(part[2])
                name = os.path.basename(part[3])
            except (IndexError, ValueError):
                print(f"{path}: skipped a malformed line: {line.rstrip()!r}")
                continue
            if step_of(name) is None:
                print(f"{path}: skipped {name}: no step in its name")
                continue
            times.append((encode, save, size, name))
    return times


def rows(times, images):
    """One dict per step, from the timed saves and the images on disk, a dict
    of name to size. An image saved twice has its last save's size."""
    logged = {name: size for _, _, size, name in times}
    steps = {}
    for encode, save, size, name in times:
        s = steps.setdefault(step_of(name), {"timed": [], "names": set()})
        s["timed"].append((encode, save, size))
        s["names"].add(name)
    for name in images:
        if step_of(name) is not None:
            steps.setdefault(step_of(name), {"timed": [], "names": set()}).setdefault(
                "disk", set()
            ).add(name)
    out = []
    for step in sorted(steps):
        s = steps[step]
        disk = s.get("disk", set())
        row = dict.fromkeys(COLUMNS, "")
        untimed = {n for n in disk if images[n] != logged.get(n)}
        row.update(step=step, ranks=0, images=len(s["timed"]) + len(disk - s["names"]))
        if not untimed:
            encode, save, size = (sum(v) for v in zip(*s["timed"]))
            write = f"{encode + save:.6f}"
            row.update(
                ranks=1,
                png_write_mean=write,
                png_write_max=write,
                png_encode=f"{encode:.6f}",
                png_file=f"{save:.6f}",
                png_bytes=size,
            )
        out.append(row)
    return out


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    log, image_dir, output = sys.argv[1:]
    images = {}
    if os.path.isdir(image_dir):
        images = {
            e.name: e.stat().st_size for e in os.scandir(image_dir) if e.is_file()
        }
    times = read_times(log)
    table = rows(times, images)
    if not table:
        sys.exit(f"{log}, {image_dir}: no image with a step in its name")
    with open(output, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        w.writerows(table)
    untimed = sum(1 for r in table if not r["ranks"])
    print(f"{len(table)} steps, {untimed} without a write time -> {output}")
    if not times:
        print(
            "No image times: this Ascent has no image-times patch (README, Ascent), "
            "the run ended before its first image (these are an earlier job's), or "
            "it could not open the file (then the run's log says so) or write to it "
            "(a full disk or quota, which nothing reports)."
        )
    elif untimed:
        saved = {name: size for _, _, size, name in times}
        named = sorted(n for n in images if step_of(n) is not None)
        missing = [n for n in named if n not in saved]
        short = [n for n in named if n in saved and images[n] != saved[n]]
        for what, names in (
            ("have no time", missing),
            ("are not the size Ascent wrote (a failed write?)", short),
        ):
            if names:
                print(f"{len(names)} images {what}, e.g. {', '.join(names[:3])}")


if __name__ == "__main__":
    main()
