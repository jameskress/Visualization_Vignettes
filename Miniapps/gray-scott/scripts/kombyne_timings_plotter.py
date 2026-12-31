import argparse
import glob
import sys


def read_file(filename, seconds):
    """Add one rank's timers to `seconds`, {path of names: time}.

    A line is "TimerId, Level, Start, End, Time, Name". A timer's time holds
    that of the timers below it (the next lines with a higher level), so only
    the path tells times apart that may be added.
    """
    path = []
    with open(filename) as f:
        for n, line in enumerate(f, 1):
            text = line.strip()
            if not text or text.startswith(("#", "TimerId")):
                continue
            parts = text.split(",", 5)
            try:
                level, time_val, name = int(parts[1]), float(parts[4]), parts[5].strip()
            except (ValueError, IndexError):
                sys.exit(f"{filename}:{n}: not a timer line, is the file cut? {text!r}")
            if level > len(path):
                sys.exit(f"{filename}:{n}: level {level} has no parent timer")
            path = path[:level] + [name]
            seconds[tuple(path)] = seconds.get(tuple(path), 0.0) + time_val
    if not path:
        sys.exit(f"{filename}: no timers")


def is_ascent(filename):
    """Some of Ascent's timings had a similar name; a line of theirs is
    "<step> <filter> <seconds>"."""
    with open(filename) as f:
        try:
            step, _, seconds = f.readline().split()
            return int(step) >= 0 and float(seconds) >= 0
        except ValueError:
            return False


def parse_and_process_kombyne_files():
    """All 'timings.*.txt' files as one tree, summed over ranks and calls."""
    timing_files = sorted(glob.glob("timings.*.txt"))
    if not timing_files:
        sys.exit("No 'timings.*.txt' files found in the current directory.")
    ascent = [f for f in timing_files if is_ascent(f)]
    if ascent:
        print(f"Left out {len(ascent)} Ascent timing files ({ascent[0]}, ...).")
        timing_files = sorted(set(timing_files).difference(ascent))
    if not timing_files:
        sys.exit("No Kombyne timing files found.")
    print(f"Found and processing {len(timing_files)} timing files...")
    seconds = {}
    for filename in timing_files:
        read_file(filename, seconds)
    # Plotly draws nothing if children exceed their parent, which rounding in
    # the file can make happen: deepest first, a parent is at least their sum.
    children = {}
    for path in sorted(seconds, key=len, reverse=True):
        seconds[path] = max(seconds[path], children.get(path, 0.0))
        children[path[:-1]] = children.get(path[:-1], 0.0) + seconds[path]
    paths = sorted(seconds)
    return {
        "ids": ["/".join(p) for p in paths],
        "parents": ["/".join(p[:-1]) for p in paths],
        "values": [seconds[p] for p in paths],
        "names": [p[-1] for p in paths],
    }


def plot_sunburst_to_pdf(
    data, output_filename="kombyne_sunburst_performance.pdf", show_plot=False
):
    """
    Creates and saves a sunburst plot as a PDF file from the processed data.
    """
    import plotly.express as px

    print("Generating sunburst plot PDF...")

    fig = px.sunburst(
        data,
        ids="ids",
        parents="parents",
        values="values",
        names="names",
        branchvalues="total",  # ensures leaves sum up to parent
        title="Kombyne Performance Breakdown (Time Summed Across All Ranks and Steps)",
    )

    fig.update_traces(textinfo="label+percent parent")
    fig.update_layout(margin=dict(t=50, l=25, r=25, b=25))

    # Note: Exporting to PDF requires the 'kaleido' package.
    # You can install it using: pip install kaleido
    try:
        # Using write_image to save as a static PDF file
        fig.write_image(output_filename, width=1200, height=1200)
        print(f"Plot saved successfully to '{output_filename}'.")
    except ValueError as e:
        sys.exit(
            f"Could not save the PDF: {e}\nIt needs the 'kaleido' package: "
            "pip install kaleido"
        )

    if show_plot:
        fig.show()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Parse and visualize Kombyne timer files into a sunburst plot PDF."
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="Display the plot interactively in a window after saving.",
    )
    args = parser.parse_args()

    processed_data = parse_and_process_kombyne_files()
    plot_sunburst_to_pdf(processed_data, show_plot=args.show)
