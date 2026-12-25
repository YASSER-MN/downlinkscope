#!/usr/bin/env python3
"""compare_links.py - compare the CSV file and the indicators of the C program on random traffic.

For each run, traffic.py makes a capture and knows the truth. Three things are
compared: the CSV file and the indicators of the program with those of
linker.py, byte for byte, and the class of each uplink with the truth.

Usage: compare_links.py PROGRAM [RUNS] [SEED]      (default: 10 runs of 300 uplinks, seed 1)
A difference gives exit code 1. The capture stays in build/compare_links.pcap.
"""

import collections
import csv
import io
import pathlib
import random
import subprocess
import sys

import make_samples as samples
import traffic

HERE = pathlib.Path(__file__).parent


def first_difference(ours: str, expected: str) -> str:
    pairs = zip(ours.splitlines() + ["(end)"], expected.splitlines() + ["(end)"])
    number, (a, b) = next((i, pair) for i, pair in enumerate(pairs, 1) if pair[0] != pair[1])
    return f"line {number}\n  program: {a}\n  linker:  {b}"


def run(program: str, seed: int, results: collections.Counter) -> str | None:
    """One capture. Give the text of the first difference, or None."""
    rng = random.Random(seed)
    delay_s, lead_us = rng.choice([1, 1, 5]), rng.choice([42500, 32500])
    simulation = traffic.Simulation(rng, 300, delay_s, lead_us)
    frames = simulation.frames()
    capture, table = pathlib.Path("build/compare_links.pcap"), pathlib.Path("build/compare_links.csv")
    capture.parent.mkdir(exist_ok=True)
    samples.write(capture, samples.ETHERNET, [(data, length) for _, data, length in frames], [time_us for time_us, _, _ in frames])
    options = ["-R", str(delay_s), "-m", str(lead_us / 1000)]

    ours = subprocess.run([program, "-r", str(capture), "-o", str(table), "-s", *options], capture_output=True, text=True, check=False)
    if ours.returncode != 0:
        return f"exit code {ours.returncode}\n{ours.stderr}"
    for output, text in (("csv", table.read_text(encoding="ascii")), ("summary", ours.stdout)):
        second = subprocess.run([sys.executable, str(HERE / "linker.py"), output, str(capture), *options],
                                capture_output=True, text=True, check=True).stdout
        if text != second:
            return f"{output}, {first_difference(text, second)}"
    rows = list(csv.DictReader(io.StringIO(table.read_text(encoding="ascii"))))
    for row, truth in zip(rows, simulation.truth, strict=True):
        if row["class"] != truth.result() or int(row["tmst"]) != truth.tmst:
            return f"class {row['class']}, the truth is {truth.result()}: {row}"
        results[row["class"]] += 1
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
    counts = ", ".join(f"{name} {results[name]}" for name in ("RX1", "RX2", "LOST", "NO_ORDER"))
    print(f"compare_links: {runs} captures, {sum(results.values())} uplinks ({counts}): equal to linker.py and to the truth")
    return 0


if __name__ == "__main__":
    sys.exit(main())
