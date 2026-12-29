#!/usr/bin/env python3
"""compare_links.py - compare the CSV file, the indicators and the delays of the C program on random traffic.

For each run, traffic.py makes a capture and knows the truth. The three texts of
the program are compared with those of linker.py, byte for byte. The class of
each uplink, and the number of accepted orders that the gateway never sent, are
compared with the truth. Then the clock of the same capture goes back at a random
place, and the three texts must be equal again.

Usage: compare_links.py PROGRAM [RUNS] [SEED]      (default: 10 runs of 300 uplinks, seed 1)
A difference gives exit code 1. The capture stays in build/compare_links.pcap.
"""

import collections
import contextlib
import csv
import io
import pathlib
import random
import re
import subprocess
import sys

import linker
import make_samples as samples
import traffic

CAPTURE, TABLE = pathlib.Path("build/compare_links.pcap"), pathlib.Path("build/compare_links.csv")


def first_difference(ours: str, expected: str) -> str:
    pairs = zip(ours.splitlines() + ["(end)"], expected.splitlines() + ["(end)"])
    number, (a, b) = next((i, pair) for i, pair in enumerate(pairs, 1) if pair[0] != pair[1])
    return f"line {number}\n  program: {a}\n  linker:  {b}"


def write_capture(frames: list[tuple[int, bytes, int]], first: int, back_us: int) -> None:
    """From the packet number `first`, the clock is `back_us` too early."""
    CAPTURE.parent.mkdir(exist_ok=True)
    times = [time_us - (back_us if i >= first else 0) for i, (time_us, _, _) in enumerate(frames)]
    base_us = min(0, *times)  # a time of a capture file is not negative
    samples.write(CAPTURE, samples.ETHERNET, [(data, length) for _, data, length in frames], [time_us - base_us for time_us in times])


def compare(program: str, delay_s: int, lead_us: int) -> tuple[str | None, str, str]:
    """The capture with the two programs: the text of the first difference or None, the table, and the indicators."""
    options = ["-R", str(delay_s), "-m", str(lead_us / 1000)]
    texts = []
    for output in ("-s", "-d"):
        ours = subprocess.run([program, "-r", str(CAPTURE), "-o", str(TABLE), output, *options], capture_output=True, text=True, check=False)
        if ours.returncode != 0:
            return f"{output}: exit code {ours.returncode}\n{ours.stderr}", "", ""
        texts.append(ours.stdout)
    table = TABLE.read_text(encoding="ascii")
    second = linker.Capture(linker.read_lines(str(CAPTURE)), delay_s * 1_000_000)
    for output, text in (("csv", table), ("summary", texts[0]), ("delays", texts[1])):
        expected = io.StringIO()
        with contextlib.redirect_stdout(expected):
            linker.WRITERS[output](second, lead_us)
        if text != expected.getvalue():
            return f"{output}, {first_difference(text, expected.getvalue())}", "", ""
    return None, table, texts[0]


def run(program: str, seed: int, results: collections.Counter) -> str | None:
    """One capture. Give the text of the first difference, or None."""
    rng = random.Random(seed)
    delay_s, lead_us = rng.choice([1, 1, 5]), rng.choice([42500, 32500])
    simulation = traffic.Simulation(rng, 300, delay_s, lead_us)
    frames = simulation.frames()
    write_capture(frames, rng.randrange(1, len(frames)), rng.choice([1_500_000, 3_000_000, 900_000_000]))
    difference, _, _ = compare(program, delay_s, lead_us)
    if difference:
        return f"the clock goes back: {difference}"
    write_capture(frames, 0, 0)
    difference, table, summary = compare(program, delay_s, lead_us)
    if difference:
        return difference
    rows = list(csv.DictReader(io.StringIO(table)))
    for row, truth, name in zip(rows, simulation.truth, simulation.classes(), strict=True):
        if row["class"] != name or int(row["tmst"]) != truth.tmst:
            return f"class {row['class']}, the truth is {name}: {row}"
        results[name] += 1
    shown = dict(re.findall(r"^  ([0-9a-f]{16}) .* (-?\d+)$", summary, re.MULTILINE))
    for gateway, count in simulation.never_sent().items():
        if int(shown[gateway]) != count:
            return f"{gateway}: {shown[gateway]} orders not sent, the truth is {count}"
        results["never sent"] += count
        results["with reports"] += 1
    return None


def main() -> int:
    program = sys.argv[1]
    runs = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    first = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    results: collections.Counter = collections.Counter()
    for seed in range(first, first + runs):
        difference = run(program, seed, results)
        if difference:
            print(f"compare_links: seed {seed}: {difference}")
            return 1
    names = ("RX1", "RX2", "LOST", "NO_ORDER", "COPY")
    counts = ", ".join(f"{name} {results[name]}" for name in names)
    print(f"compare_links: {runs} captures, {sum(results[name] for name in names)} uplinks ({counts}), "
          f"{results['never sent']} orders never sent by {results['with reports']} gateways: equal to linker.py and to the truth")
    return 0


if __name__ == "__main__":
    sys.exit(main())
