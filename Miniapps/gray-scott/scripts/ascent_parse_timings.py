import glob
import json
import re
import sys


def rank_of(filename):
    """The number in '..._123.csv' or '....123.txt', or None."""
    match = re.search(r"[_.](\d+)\.(?:txt|csv)$", filename)
    return int(match.group(1)) if match else None


def is_kombyne(filename):
    """Kombyne's timers have a similar name, and start with "#KOMBYNE"."""
    with open(filename) as f:
        return f.readline().startswith("#KOMBYNE")


def read_rank(filename):
    """{step: {operation: seconds}} of one rank's file.

    A line is "<step> <filter> <seconds>": the step is flow's count of
    executions, which starts at 0 in each run. "[total]" ends each step, so a
    step that goes on after it is another run's.
    """
    steps = {}
    last = -1
    with open(filename) as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                step, operation, seconds = line.split()
                step, seconds = int(step), float(seconds)
            except ValueError:
                sys.exit(f"{filename}:{n}: not '<step> <filter> <seconds>': {line!r}")
            if step < last or "[total]" in steps.get(step, {}):
                sys.exit(
                    f"{filename}:{n}: step {step} starts again: the file holds "
                    "more than one run (Ascent appends). Remove the old files and run again."
                )
            last = step
            times = steps.setdefault(step, {})
            times[operation] = times.get(operation, 0.0) + seconds
    if not steps:
        sys.exit(f"{filename}: no times. Remove it if it is not a rank of this run.")
    return steps


def parse_ascent_timings():
    """Combine the ranks' timing files into one JSON file:
    {operation: {step: [rank 0's seconds, rank 1's, ...]}}, with null where a
    rank has no time for that operation in that step (not measured, not 0).
    """
    files = glob.glob("timings.*.txt") + glob.glob("ascent_filter_times_*.csv")
    files = sorted((f for f in files if rank_of(f) is not None), key=rank_of)
    if not files:
        sys.exit("No 'timings.*.txt' or 'ascent_filter_times_*.csv' files found.")
    kombyne = [f for f in files if is_kombyne(f)]
    if kombyne:
        print(f"Left out {len(kombyne)} Kombyne timing files ({kombyne[0]}, ...).")
        other = set(kombyne)
        files = [f for f in files if f not in other]
    if not files:
        sys.exit("No Ascent timing files found.")
    print(f"Found {len(files)} timing files.")
    ranks = [read_rank(f) for f in files]
    steps = sorted({step for rank in ranks for step in rank})
    operations = sorted(
        {op for rank in ranks for times in rank.values() for op in times}
    )
    output_data = {
        op: {
            str(step): [rank.get(step, {}).get(op) for rank in ranks] for step in steps
        }
        for op in operations
    }

    # --- Write the correctly structured JSON file ---
    output_filename = "ascent_timings_summary.json"
    with open(output_filename, "w") as f:
        json.dump(output_data, f, indent=4)

    print(f"Successfully created correctly ordered summary file: {output_filename}")


if __name__ == "__main__":
    parse_ascent_timings()
