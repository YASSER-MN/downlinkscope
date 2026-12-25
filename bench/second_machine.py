#!/usr/bin/env python3
"""second_machine.py - E6: the two limits of E1 on another computer, next to those of the first one.

Usage: second_machine.py [--data data]
         reads data/e6/runs.csv, data/e1/limits.csv and data/prediction-limits.csv, writes data/e6/limits.csv

The time p of the server depends on the computer, so the interval that was published for E1 is not a prediction for the
second one. The question is: does the equation, with the p of the second machine itself, give the limits that this machine
measures? The rule is in docs/spec/SPEC.md, section 18. It was fixed before the first run of E6.
Exit code: 0 also if a limit is not near the equation, because this is a result. 2 an error.
"""

import argparse
import collections
import pathlib
import sys

from analyse import WINDOWS, equation, limit, write
from measures import read_csv

FIELDS = ["machine", "window", "limit_ms", "limit_low_ms", "limit_high_ms", "p_ms", "equation_ms", "equation_difference_ms", "equation_confirmed"]
# E6 has three runs for each delay and steps of 5 ms, and E1 has five runs and steps of 2 ms, so its limits are less precise. In
# 6000 simulated campaigns with the runs of e0, 95 % of the differences were below 3.2 ms (RX1) and 1.6 ms (RX1 or RX2).
TOLERANCE_MS = {"RX1": 4.0, "in_time": 2.0}


def lines_of(data: pathlib.Path) -> list[dict]:
    """The first machine, then the second one."""
    lines = [{"machine": "first"} | {name: row[name] for name in FIELDS[1:]} for row in read_csv(data / "e1/limits.csv")]
    predictions = {row["window"]: row for row in read_csv(data / "prediction-limits.csv") if row["experiment"] == "e1"}
    runs = read_csv(data / "e6/runs.csv")
    groups = collections.defaultdict(list)
    for run in runs:
        groups[float(run["delay_ms"])].append(run)
    for window, classes in WINDOWS.items():
        found = limit(groups, classes)
        if found is None:
            raise ValueError(f"the rate of {window} does not cross 50 %: the delays of the runs are too short or too long")
        line = equation(predictions[window], runs, found[0])
        line["equation_confirmed"] = int(abs(float(line["equation_difference_ms"])) <= TOLERANCE_MS[window])
        names = ("limit_ms", "limit_low_ms", "limit_high_ms")
        lines.append({"machine": "second", "window": window} | dict(zip(names, (f"{value:.1f}" for value in found), strict=True)) | line)
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare the limits of E1 on two machines")
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"))
    args = parser.parse_args()
    try:
        lines = lines_of(args.data)
        with (args.data / "e6/limits.csv").open("w", newline="", encoding="ascii") as handle:
            write(lines, handle)
    except (OSError, ValueError, KeyError, IndexError) as exc:
        print(f"second_machine.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    write(lines, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
