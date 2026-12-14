"""Print what concurrency.sh saved as the Markdown tables of the Benchmarks page, and its figures.

python table.py results
"""

import re
import statistics
import sys
from pathlib import Path

# Each server, with the frameworks that ran under it, so that each table compares like with like
GROUPS = {
    "Waitress": {"Cylinder": "waitress", "Flask": "flask-waitress"},
    "Gunicorn": {"Cylinder": "gunicorn", "Flask": "flask-gunicorn"},
    "Uvicorn, async pages": {"Cylinder": "asgi-async", "Starlette": "starlette-async"},
    "Uvicorn, plain pages": {"Cylinder": "asgi-sync", "Starlette": "starlette-sync"},
}
SECONDS = {"us": 1e-6, "ms": 1e-3, "s": 1}
DECIMAL_BELOW_MS = 10  # a time under this many milliseconds gets one decimal


def seconds(text):
    """Read a time as h2load prints one, such as 437us, 5.55ms, or 15.09s."""
    number, unit = re.fullmatch(r"([\d.]+)([a-z]+)", text).groups()
    return float(number) * SECONDS[unit]


def ms(value):
    return f"{value:.1f}" if value < DECIMAL_BELOW_MS else f"{value:,.0f}"


def section(text, title):
    """The lines that follow "== title", up to the next section."""
    return text.split(f"== {title}\n", 1)[1].split("\n== ", 1)[0]


def hey(text):
    """The median and the slowest request in ms, and how many of the 100 got no answer, from hey's report."""
    answered = sum(int(n) for n in re.findall(r"\[\d+\]\s+(\d+) responses", text))
    median = re.search(r"50% in ([\d.]+) secs", text)
    if not median:  # hey prints no percentiles when none, or too few, were answered
        return None, None, 100 - answered
    median = float(median[1]) * 1000
    slowest = float(re.search(r"Slowest:\s+([\d.]+) secs", text)[1]) * 1000
    return median, slowest, 100 - answered


def ps(text):
    # The last line: ps may warn first about the size of the terminal
    rss_kb, threads = text.strip().splitlines()[-1].split()
    return int(rss_kb) / 1024, int(threads)


def h2load(text):
    """Answers with a 2xx status, and the slowest request in s, from h2load's report."""
    slowest = re.search(r"time for request:\s+\S+\s+(\S+)", text)
    return {
        "answered": int(re.search(r"status codes: (\d+) 2xx", text)[1]),
        "slowest": seconds(slowest[1]) if slowest else None,
    }


def concurrency(text):
    return {
        "wait": int(section(text, "wait")),
        "idle": hey(section(text, "hey, none waiting")),
        "loaded": hey(section(text, "hey, all waiting")),
        "memory": ps(section(text, "ps, all waiting")),
        **h2load(section(text, "h2load")),
    }


def results(folder, read):
    """The runs that a script saved in folder, read by read(), by (mode, N), and the numbers N."""
    runs = {}
    for path in folder.glob("*.txt"):
        mode, n = path.stem.rsplit("-", 1)
        runs[mode, int(n)] = read(path.read_text(encoding="utf-8"))
    return runs, sorted({n for _, n in runs})


def bold_best(cells, best):
    """Bold each part of the cells, in place, that is better than the same part of every other cell."""
    for part in range(min((len(cell) for cell in cells), default=0)):
        value, text = best((cell[part] for cell in cells), key=lambda value_text: value_text[0])
        texts = [cell[part][1] for cell in cells]
        # Bold only a figure that differs from the others as printed: no winner in a tie
        if len(cells) > 1 and texts.count(text) == 1:
            cells[texts.index(text)][part] = (value, f"**{text}**")


def table(title, columns, best):
    """Print a row for each framework, grouped by server, with the best figure of each group in bold.

    columns holds (heading, cell) pairs, where cell(mode) gives a list of (value, text) parts, shown with "/"
    between them, or None where the mode did not run. best is min or max, whichever picks the better value.
    """
    print(f"\n{title}\n\n| Server | Framework | " + " | ".join(heading for heading, _ in columns) + " |")
    print("| --- | --- |" + " ---: |" * len(columns))
    for server, frameworks in GROUPS.items():
        rows = [(name, [cell(mode) for _, cell in columns]) for name, mode in frameworks.items()]
        for column in range(len(columns)):
            bold_best([row[column] for _, row in rows if row[column]], best)
        label = server
        for name, row in rows:
            if any(row):
                texts = (" / ".join(text for _, text in cell) if cell else "" for cell in row)
                print(f"| {label} | {name} | " + " | ".join(texts) + " |")
                label = ""


def column(runs, n, read):
    """A cell for table(): read(run, n) of each mode's run with n, or None where there is none."""
    return lambda mode: read(runs[mode, n], n) if (mode, n) in runs else None


def quick(run, _):
    median, slowest, unanswered = run["loaded"]
    if median is None:
        return [(float("inf"), f"{100 - unanswered} of 100 answered")]
    return [
        (median, ms(median)),
        (slowest, ms(slowest) + (f" ({unanswered} unanswered)" if unanswered else "")),
    ]


def each(runs, levels):
    """A cell for table(): the memory that each waiting request added, from the fewest waiting to the most."""

    def cell(mode):
        if (mode, levels[0]) not in runs or (mode, levels[-1]) not in runs or levels[0] == levels[-1]:
            return None
        added = runs[mode, levels[-1]]["memory"][0] - runs[mode, levels[0]]["memory"][0]
        kb = added * 1024 / (levels[-1] - levels[0])
        return [(kb, f"{kb:.0f} KB")]

    return cell


def notes(runs, levels):
    """A line for each mode with the figures that the page gives in its text."""
    for server, frameworks in GROUPS.items():
        for name, mode in frameworks.items():
            mine = [(n, runs[mode, n]) for n in levels if (mode, n) in runs]
            if not mine:
                continue
            idle = statistics.median(run["idle"][0] for _, run in mine)
            answered = ", ".join(
                f"{'all' if run['answered'] == n else format(run['answered'], ',')} at {n:,}"
                for n, run in mine
            )
            late = ", ".join(
                f"{run['slowest'] - run['wait']:.1f} s at {n:,}" for n, run in mine if run["slowest"]
            )
            print(
                f"{name} under {server}: answered {answered}; a quick request with none waiting {ms(idle)} ms; "
                f"{mine[-1][1]['memory'][1]:,} threads at {mine[-1][0]:,}; "
                f"the last answer past its wait {late}"
            )


def main():
    runs, levels = results(Path(sys.argv[1]) / "concurrency", concurrency)
    table(
        "A quick request while they wait, median / slowest, ms",
        [(f"{n:,}", column(runs, n, quick)) for n in levels],
        min,
    )
    memory = [
        (f"{n:,}", column(runs, n, lambda run, _: [(run["memory"][0], f"{run['memory'][0]:,.0f}")]))
        for n in levels
    ]
    table("Memory with all of them waiting, MB", [*memory, ("Each", each(runs, levels))], min)
    print()
    notes(runs, levels)


main()
