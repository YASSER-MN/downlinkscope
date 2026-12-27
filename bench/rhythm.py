#!/usr/bin/env python3
"""rhythm.py - the server has two speeds. When are its answers fast?

Usage: rhythm.py FOLDER     (data/e1: it reads runs.csv and runs/, and writes rhythm.csv)

p is the time of the server for one uplink. In E1 it has two groups of values: near 315 ms and near 345 ms. This program
shows that the fast answers do not come at random: they come back at equal intervals.

  1. An uplink is fast if its p is below 320 ms.
  2. The common period. The moments of the fast uplinks of a run are points on a circle whose length is the period. If the period is
     right, they are close together: the length of their mean vector (0 to 1), minus the one of all the uplinks of the run, because
     the uplinks themselves have a rhythm. The common period has the largest mean of this value over the runs, from 5 to 30 s. A
     period below 4.4 s is not possible to see with one uplink every 2.2 s.
  3. Each run has its own period, at most 0.5 s from the common one, and its own moment 0: the centre of its fast uplinks. A run
     counts if it has 4 fast uplinks or more and if their mean vector is 0.6 or longer.
  4. All the uplinks of these runs, also the slow ones, go into 25 parts of the period: one line of rhythm.csv for each part.

A search always finds a best period, also if there is none. So each line has a quantity that the search does not use: k, the time of
the gateway program between the arrival of the order for RX1 and its decision. This program does not know the server. If the whole
computer is faster at some moments, k is shorter at the same moments.

Only the standard library is necessary. Exit code: 0, 2 for an error.
"""

import csv
import json
import math
import pathlib
import statistics
import sys

from measures import read_csv, round_trips_us, to_us, way_us

FAST_US = 320_000
PERIODS_S = (5.0, 30.0, 0.02)  # from, to, step of the common period
NEAR_S, FINE_S = 0.5, 0.005  # the own period of a run
FEWEST, CLOSE = 4, 0.6
PARTS = 25

Uplink = tuple[float, int, int | None]  # moment in s, p and k in us


def uplinks_of(folder: pathlib.Path, name: str) -> list[Uplink]:
    """The uplinks of a run with an order for RX1. The moment is the arrival at the server: the delay of the link is in it."""
    env = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    round_trip = way_us(round_trips_us(env), "")
    lines = []
    for tool, gateway in zip(read_csv(folder / f"{name}.tool.csv"), read_csv(folder / f"{name}.gateway.csv"), strict=True):
        if tool["rx1_arrival_ms"]:
            lead = to_us(tool["rx1_margin_ms"]) + to_us(tool["m_ms"])
            k = lead - int(gateway["lead_us_rx1"]) if gateway["lead_us_rx1"] else None
            lines.append((float(tool["time_s"]) + round_trip / 2e6, to_us(tool["rx1_arrival_ms"]) - round_trip, k))
    return lines


def mean_vector(moments: list[float], period: float) -> tuple[float, float]:
    x = statistics.fmean(math.cos(2 * math.pi * moment / period) for moment in moments)
    y = statistics.fmean(math.sin(2 * math.pi * moment / period) for moment in moments)
    return x, y


def fast_moments(run: list[Uplink]) -> list[float]:
    return [moment for moment, p, _ in run if p < FAST_US]


def common_period(runs: list[list[Uplink]]) -> tuple[float, float]:
    """The period, and the mean length of the vectors at this period (0: no rhythm, 1: all the fast uplinks at one moment)."""
    pairs = [(fast_moments(run), [moment for moment, *_ in run]) for run in runs if len(fast_moments(run)) >= FEWEST]
    if not pairs:
        raise ValueError(f"no run has {FEWEST} fast uplinks")
    first, last, step = PERIODS_S
    best = (0.0, 0.0)
    for index in range(round((last - first) / step) + 1):
        period = first + index * step
        lengths = [math.dist(mean_vector(fast, period), mean_vector(every, period)) for fast, every in pairs]
        best = max(best, (statistics.fmean(lengths), period))
    return best[1], best[0]


def own_rhythm(run: list[Uplink], near: float) -> tuple[float, float] | None:
    """The period and the moment 0 of one run."""
    fast = fast_moments(run)
    if len(fast) < FEWEST:
        return None
    steps = round(NEAR_S / FINE_S)
    length, period = max((math.hypot(*mean_vector(fast, near + step * FINE_S)), near + step * FINE_S) for step in range(-steps, steps + 1))
    if length < CLOSE:
        return None
    x, y = mean_vector(fast, period)
    return period, math.atan2(y, x) / (2 * math.pi) * period


def folded(runs: list[list[Uplink]], near: float) -> tuple[list[list[Uplink]], list[float]]:
    """The uplinks in each part of the period, and the period of each run that counts."""
    parts: list[list[Uplink]] = [[] for _ in range(PARTS)]
    periods = []
    for run in runs:
        rhythm = own_rhythm(run, near)
        if rhythm is None:
            continue
        period, zero = rhythm
        periods.append(period)
        for uplink in run:
            parts[int(((uplink[0] - zero) / period + 0.5) % 1 * PARTS)].append(uplink)
    return parts, periods


def percentile(values: list[int], percent: int) -> str:
    """In ms, with the rule of the tool: rank, rounded up."""
    ordered = sorted(values)
    return f"{ordered[max(1, (percent * len(ordered) + 99) // 100) - 1] / 1000:.3f}"


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: rhythm.py FOLDER", file=sys.stderr)
        return 2
    folder = pathlib.Path(sys.argv[1])
    try:
        runs = [uplinks_of(folder / "runs", run["run"]) for run in read_csv(folder / "runs.csv")]
        near, length = common_period(runs)
        parts, periods = folded(runs, near)
        if not all(parts):
            raise ValueError("a part of the period has no uplink")
        period = statistics.median(periods)
        lines = []
        for index, part in enumerate(parts):
            p, k = [uplink[1] for uplink in part], [uplink[2] for uplink in part if uplink[2] is not None]
            lines.append({
                "moment_s": f"{((index + 0.5) / PARTS - 0.5) * period:.2f}", "uplinks": len(part), "p_10_ms": percentile(p, 10),
                "p_50_ms": percentile(p, 50), "p_90_ms": percentile(p, 90), "k_50_ms": percentile(k, 50),
                "fast_pct": f"{100 * sum(value < FAST_US for value in p) / len(p):.1f}",
            })  # fmt: skip
        with (folder / "rhythm.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, list(lines[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(lines)
    except (OSError, ValueError, KeyError) as exc:
        print(f"rhythm.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    every = [uplink for run in runs for uplink in run]
    fast = [uplink for uplink in every if uplink[1] < FAST_US]
    slow = [uplink for uplink in every if uplink[1] >= FAST_US]
    long = period * statistics.fmean(float(line["fast_pct"]) for line in lines) / 100
    print(f"{len(every)} uplinks, {100 * len(fast) / len(every):.1f} % fast. p: {percentile([p for _, p, _ in fast], 50)} and "
          f"{percentile([p for _, p, _ in slow], 50)} ms (medians). k: {percentile([k for *_, k in fast if k is not None], 50)} and "
          f"{percentile([k for *_, k in slow if k is not None], 50)} ms\n"
          f"The fast answers come back every {period:.2f} s, for about {long:.1f} s. {len(periods)} of {len(runs)} runs count, "
          f"mean vector {length:.2f}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
