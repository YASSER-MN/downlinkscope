#!/usr/bin/env python3
"""steps.py - time of each step of ChirpStack between an uplink and its order.

Usage: steps.py LOG [--from TIME] [--to TIME] [--csv FILE]     (TIME: 2026-12-24T21:30:00Z)

LOG comes from 'bench.sh log'. ChirpStack 4.20.1 writes five lines for each
confirmed uplink:
  a  Uplink received            after the deduplication
  b  Device partially updated   the first write to PostgreSQL is done
  c  Downlink-frame saved       after a wait of 100 ms, saved in Redis
  d  Device partially updated   the second write to PostgreSQL is done
  e  Sending downlink frame     the order leaves
Not in these steps: the deduplication before a (a wait of about 200 ms), and the
gateway bridge. An uplink that has not exactly these five lines, or that starts
before the order of another one leaves, is counted as not used.
Only the standard library is necessary.
"""

import argparse
import csv
import datetime
import itertools
import pathlib
import re
import sys

from measures import five_numbers

TEXTS = {
    "Uplink received": "a", "Device partially updated": "write", "Downlink-frame saved": "c",
    "Sending downlink frame": "e",
}  # fmt: skip
ORDER = ["a", "write", "c", "write", "e"]
COLOUR = re.compile(r"\x1b\[[0-9;]*m")
# Only the part "up" of the log: the TX_ACK makes a write too, in the part "tx_ack".
LINE = re.compile(rf"(\S+Z) +INFO up\{{deduplication_id=([0-9a-f-]+)\}}.*?: ({'|'.join(TEXTS)})\b(.*)")
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)


def to_time_us(text: str) -> int:
    time = datetime.datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError(f"a time without a time zone: {text}")
    return (time - EPOCH) // datetime.timedelta(microseconds=1)


def read_log(text: str, start: int | None = None, end: int | None = None) -> tuple[list[list[int]], int]:
    """The five times of each uplink that is used, and the number of those that are not used.
    start is inside and end is outside. The first line of an uplink counts."""
    uplinks: dict[str, list[tuple[str, int]]] = {}
    other_types = set()
    for line in COLOUR.sub("", text).splitlines():
        match = LINE.match(line)
        if match is None:
            continue
        time, number, message, rest = match.groups()
        if message == "Uplink received" and "f_type=ConfirmedDataUp" not in rest:
            other_types.add(number)
        uplinks.setdefault(number, []).append((TEXTS[message], to_time_us(time)))

    ordered = sorted((lines for number, lines in uplinks.items() if number not in other_types), key=lambda x: x[0][1])
    mixed = set()
    for left, right in itertools.pairwise(range(len(ordered))):
        if ordered[right][0][1] < ordered[left][-1][1]:
            mixed |= {left, right}

    used, unused = [], 0
    for index, lines in enumerate(ordered):
        first = lines[0][1]
        if (start is not None and first < start) or (end is not None and first >= end):
            continue
        if index in mixed or [name for name, _ in lines] != ORDER:
            unused += 1
        else:
            used.append([time for _, time in lines])
    return used, unused


def table(uplinks: list[list[int]]) -> list[str]:
    steps = {
        **{f"{'abcde'[at]} to {'abcde'[at + 1]}": [times[at + 1] - times[at] for times in uplinks] for at in range(4)},
        "a to e": [times[4] - times[0] for times in uplinks],
        "(a to b) + (c to d)": [times[1] - times[0] + times[3] - times[2] for times in uplinks],
    }
    lines = [f"{'ms':20}" + "".join(f"{name:>10}" for name in ("min", "5 %", "50 %", "95 %", "max"))]
    for name, values in steps.items():
        lines.append(f"{name:20}" + "".join(f"{value / 1000:10.3f}" for value in five_numbers(values)))
    return lines


def write_csv(path: pathlib.Path, uplinks: list[list[int]]) -> None:
    with path.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["time_utc", "a_b_ms", "b_c_ms", "c_d_ms", "d_e_ms"])
        for times in uplinks:
            time = EPOCH + datetime.timedelta(microseconds=times[0])
            steps = [f"{(right - left) / 1000:.3f}" for left, right in itertools.pairwise(times)]
            writer.writerow([time.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), *steps])


def main() -> int:
    parser = argparse.ArgumentParser(description="Time of each step of ChirpStack, from its log")
    parser.add_argument("log", type=pathlib.Path)
    parser.add_argument("--from", dest="start", metavar="TIME", help="first time that is used")
    parser.add_argument("--to", dest="end", metavar="TIME", help="first time that is not used any more")
    parser.add_argument("--csv", type=pathlib.Path, metavar="FILE", help="also write one line for each used uplink")
    args = parser.parse_args()
    try:
        start, end = (None if text is None else to_time_us(text) for text in (args.start, args.end))
        uplinks, unused = read_log(args.log.read_text(encoding="utf-8"), start, end)
        if not uplinks:
            raise ValueError(f"no complete uplink, {unused} not used")
        if args.csv:
            write_csv(args.csv, uplinks)
    except (OSError, ValueError) as exc:
        print(f"steps.py: error: {exc}", file=sys.stderr)
        return 2
    print(f"{len(uplinks)} uplinks used, {unused} not used")
    print("\n".join(table(uplinks)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
