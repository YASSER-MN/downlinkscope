#!/usr/bin/env python3
"""causes.py - why did the gateway refuse the orders? One line for each setting of an experiment.

Usage: causes.py FOLDER     (data/e1: it reads runs.csv and runs/*.tool.csv, and writes causes.csv)

The columns of the setting are those of points.csv. Then, for the orders of each window, the
number of each answer of the gateway:
  NONE               accepted, also with a warning
  TOO_LATE           the lead time (start of the order minus its arrival) is between 0 and m
  TOO_EARLY          here always a late order: its start is already over when it arrives. The gateway
                     subtracts two unsigned 32-bit numbers, so the time looks far in the future
  COLLISION_PACKET   the queue has another order at the same time
  OTHER              another text
  NO_TX_ACK          no answer in the capture: the TX_ACK can only be missing at the gateway itself
The six numbers together are all the orders of the window. radio_busy: accepted orders that the radio
did not transmit, because it still sent another one. no_order: uplinks without an order (lost
datagrams). The margin is the lead time minus m, of all the orders of the window (5, 50 and 95 %).
Only confirmed and complete uplinks count, as in the rates. A copy of a frame (class COPY) does not count.
Only the standard library is necessary.
"""

import collections
import csv
import pathlib
import sys

from analyse import columns, order_of_settings, setting
from measures import five_numbers, read_csv, to_us

ANSWERS = ("NONE", "TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "OTHER", "NO_TX_ACK")


def answer_name(text: str) -> str:
    if text.startswith("warn:"):
        return "NONE"
    return text if text in ANSWERS else "OTHER"


def cause_line(names: tuple, key: tuple, tools: list[list[dict]]) -> dict:
    """names, key: the columns and the values of the setting. tools: the lines of the tool, one list for each run."""
    rows = [row for tool in tools for row in tool if row["confirmed"] == "1" and row["complete"] == "1" and row["class"] != "COPY"]
    line = {name: value if isinstance(value, str) else f"{value:g}" for name, value in zip(names, key, strict=True)}
    line |= {"runs": len(tools), "uplinks": len(rows)}
    margins = {}
    for window in ("rx1", "rx2"):
        orders = [row for row in rows if row[f"{window}_arrival_ms"]]
        counts = collections.Counter(answer_name(row[f"{window}_answer"]) for row in orders)
        line |= {f"{window}_{answer}": counts[answer] for answer in ANSWERS}
        values = [f"{value / 1000:.3f}" for value in five_numbers([to_us(row[f"{window}_margin_ms"]) for row in orders])[1:4]] \
            if orders else [""] * 3  # fmt: skip
        margins |= {f"{window}_margin_{part}_ms": value for part, value in zip((5, 50, 95), values, strict=True)}
    line["radio_busy"] = sum(row["radio_busy"] == "1" for row in rows)
    line["no_order"] = sum(row["class"] == "NO_ORDER" for row in rows)
    return line | margins


def causes(folder: pathlib.Path) -> list[dict]:
    groups = collections.defaultdict(list)
    for run in read_csv(folder / "runs.csv"):
        groups[setting(folder.name, run)].append(read_csv(folder / "runs" / f"{run['run']}.tool.csv"))
    return [cause_line(columns(folder.name), key, groups[key]) for key in sorted(groups, key=order_of_settings)]


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: causes.py FOLDER", file=sys.stderr)
        return 2
    folder = pathlib.Path(sys.argv[1]).resolve()
    try:
        lines = causes(folder)
        with (folder / "causes.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, list(lines[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(lines)
    except (OSError, ValueError, KeyError, IndexError) as exc:
        print(f"causes.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"{folder.name}: {len(lines)} settings, {sum(line['uplinks'] for line in lines)} uplinks", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
