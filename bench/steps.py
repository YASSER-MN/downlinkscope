#!/usr/bin/env python3
"""steps.py - time of each step of ChirpStack between an uplink and its order.

Usage: steps.py LOG [--from TIME] [--to TIME] [--csv FILE]     (TIME: 2026-12-24T21:30:00Z)
       steps.py --compare FOLDER     (a stored campaign: runs.csv, runs/*.tool.csv, steps.csv)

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
--compare is a validation of the tool: p of each uplink, from the capture, and the sum of its
four steps, from the log of the server, are two measurements of the same work.
Only the standard library is necessary.
"""

import argparse
import bisect
import csv
import datetime
import itertools
import pathlib
import re
import statistics
import sys

from measures import five_numbers, read_csv, to_us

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


# --- Comparison with the tool ---------------------------------------------

START_US = 60 * 10**6  # the first uplink of a run comes less than 60 s after the date of the run
NEAR_US = 10**6  # the uplinks of e0 are 2.2 s apart


def nearest(times: list[int], time: int) -> int:
    at = bisect.bisect_left(times, time)
    return min(range(max(0, at - 1), min(len(times), at + 1)), key=lambda index: abs(times[index] - time))


def pair_run(uplinks: list[int], log: list[int]) -> list[int | None]:
    """The line of the log for each uplink of one run, or None. The two clocks differ by one constant: the one
    that gives the smallest sum of the distances. An uplink without a near line counts as NEAR_US."""
    if not log:
        return [None] * len(uplinks)
    best: tuple[int, list[int | None]] | None = None
    for constant in sorted({line - uplink for line in log for uplink in uplinks[:3]}):
        total, found = 0, []
        for uplink in uplinks:
            index = nearest(log, uplink + constant)
            distance = abs(log[index] - uplink - constant)
            total += min(distance, NEAR_US)
            found.append(index if distance < NEAR_US else None)
        if best is None or total < best[0]:
            best = total, found
    return best[1]


def compare(folder: pathlib.Path) -> list[tuple[int, int]]:
    """(p of the tool, sum of the four steps) in us, for each uplink that has its line in the log."""
    lines = read_csv(folder / "steps.csv")
    times = [to_time_us(line["time_utc"]) for line in lines]
    pairs, used = [], set()
    for run in read_csv(folder / "runs.csv"):
        rows = read_csv(folder / "runs" / f"{run['run']}.tool.csv")
        uplinks = [to_us(row["time_s"] + "e3") for row in rows]
        start = to_time_us(run["date"])
        first = bisect.bisect_left(times, start)
        last = bisect.bisect_right(times, start + START_US + uplinks[-1] - uplinks[0])
        for row, index in zip(rows, pair_run(uplinks, times[first:last]), strict=True):
            if index is None or not row["rx1_arrival_ms"]:
                continue
            if first + index in used:
                raise ValueError(f"{run['run']}: two uplinks with one line of the log")
            used.add(first + index)
            steps = sum(to_us(lines[first + index][name]) for name in ("a_b_ms", "b_c_ms", "c_d_ms", "d_e_ms"))
            pairs.append((to_us(row["rx1_arrival_ms"]) - to_us(run["round_trip_avg_ms"]), steps))
    return pairs


def comparison(pairs: list[tuple[int, int]]) -> list[str]:
    _, low, middle, high, _ = five_numbers([p - steps for p, steps in pairs])
    return [
        f"{len(pairs)} uplinks, correlation {statistics.correlation(*zip(*pairs, strict=True)):.3f}",
        f"p minus the four steps in ms: 5 % {low / 1000:.3f}, 50 % {middle / 1000:.3f}, 95 % {high / 1000:.3f}",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Time of each step of ChirpStack, from its log")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("log", type=pathlib.Path, nargs="?")
    source.add_argument("--compare", type=pathlib.Path, metavar="FOLDER", help="compare a stored campaign with the tool")
    parser.add_argument("--from", dest="start", metavar="TIME", help="first time that is used")
    parser.add_argument("--to", dest="end", metavar="TIME", help="first time that is not used any more")
    parser.add_argument("--csv", type=pathlib.Path, metavar="FILE", help="also write one line for each used uplink")
    args = parser.parse_args()
    try:
        if args.compare:
            print("\n".join(comparison(compare(args.compare))))
            return 0
        start, end = (None if text is None else to_time_us(text) for text in (args.start, args.end))
        uplinks, unused = read_log(args.log.read_text(encoding="utf-8"), start, end)
        if not uplinks:
            raise ValueError(f"no complete uplink, {unused} not used")
        if args.csv:
            write_csv(args.csv, uplinks)
    except (OSError, ValueError, KeyError) as exc:
        print(f"steps.py: error: {exc}", file=sys.stderr)
        return 2
    print(f"{len(uplinks)} uplinks used, {unused} not used")
    print("\n".join(table(uplinks)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
