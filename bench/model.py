#!/usr/bin/env python3
"""model.py - prediction of the losses for a delay of the network, from measured values.

Usage: model.py FOLDER... [-m 42.5] [-R 1] [--rx-window 0] [--p-shift 0] [--delays START:STOP:STEP ...]

An uplink leaves the gateway at 0. The network has the delay d in each direction,
and each round trip needs the time e more. The server needs the time p. So the
order for RX1 arrives at 2 d + e + p. The gateway reads its clock after the time
k, and it needs the time m before a transmission. If the order is late, the
refusal goes to the server, the bridge sends the order for RX2 after the time p2,
and this order arrives after one more round trip:

  RX1   if 2 d + e + p + m + k < R
  RX2   else, if 4 d + 2 e + p + p2 + m + k < R + 1 s
  lost  else

This is the default setting of the server. With --rx-window 2 (rx_window of ChirpStack),
there is only the order for RX2, and it leaves directly:

  RX2   if 2 d + e + p + m + k < R + 1 s

--p-shift is for another waiting time of the server: it is added to each value of p.

p is not one number: each measured value of p gives one result, and the output is
the part of the values with each result. p2, e and k are medians. The interval is
the same calculation with the values of p of each run alone: the lowest and the
highest rate. The model has no loss of datagrams and no busy radio, and it assumes
that p does not depend on d. All calculations use whole microseconds.
"""

import argparse
import csv
import dataclasses
import json
import pathlib
import sys

from measures import five_numbers, lead_differences_us, median, p2_samples_us, p_samples_us, read_csv, to_us

US_PER_S = 10**6


@dataclasses.dataclass(frozen=True)
class Times:
    """All in microseconds."""

    e: int
    p2: int
    k: int
    lead_time: int
    rx1_delay: int
    rx_window: int = 0  # of ChirpStack. 0: RX1, then RX2 after a refusal. 2: only RX2
    p_shift: int = 0  # added to each value of p: another waiting time of the server


class Measured:
    """The values of all the runs."""

    def __init__(self) -> None:
        self.p: list[list[int]] = []  # one list for each run
        self.e: list[int] = []
        self.p2: list[int] = []
        self.k: list[int] = []

    def add(self, path: pathlib.Path) -> None:
        """path: NAME.json. The file NAME.gateway.csv is not necessary."""
        env = json.loads(path.read_text(encoding="utf-8"))
        round_trip = to_us(str(env["round_trip_ms"]["avg"]))
        tool = read_csv(path.with_name(path.stem + ".tool.csv"))
        p = p_samples_us(tool, round_trip)
        if not p:
            raise ValueError(f"{path}: no order for RX1")
        self.p.append(p)
        if env["delay_ms"] > 0:
            self.e.append(round_trip - 2 * to_us(str(env["delay_ms"])))
        self.p2 += p2_samples_us(tool, round_trip)
        gateway = path.with_name(path.stem + ".gateway.csv")
        if gateway.exists():
            log = read_csv(gateway)
            if [row["tmst"] for row in log] != [row["tmst"] for row in tool]:
                raise ValueError(f"{gateway}: not the uplinks of the tool")
            self.k += [-value for value in lead_differences_us(log, tool)]


def delays_us(ranges: list[str]) -> list[int]:
    """Each range is START:STOP:STEP in ms, with STOP included. Sorted, each value one time."""
    delays = set()
    for text in ranges:
        parts = [to_us(part) for part in text.split(":")]
        if len(parts) != 3 or not 0 <= parts[0] <= parts[1] or parts[2] <= 0:
            raise ValueError(f"not START:STOP:STEP: '{text}'")
        delays.update(range(parts[0], parts[1] + 1, parts[2]))
    return sorted(delays)


def shares(samples: list[int], delay: int, times: Times) -> tuple[int, int, int]:
    """Number of samples with the result RX1, RX2 and lost."""
    gateway = times.lead_time + times.k
    rx1 = rx2 = 0
    for sample in samples:
        p = sample + times.p_shift
        if times.rx_window == 2:
            rx2 += 2 * delay + times.e + p + gateway < times.rx1_delay + US_PER_S
        elif 2 * delay + times.e + p + gateway < times.rx1_delay:
            rx1 += 1
        elif 4 * delay + 2 * times.e + p + times.p2 + gateway < times.rx1_delay + US_PER_S:
            rx2 += 1
    return rx1, rx2, len(samples) - rx1 - rx2


def half_delays_us(samples: list[int], times: Times) -> tuple[int, int]:
    """The first delay where fewer than half of the uplinks get their order in time for RX1, and
    the first one where fewer than half get it in time for RX1 or RX2. With R of 2 s or more,
    the two are equal: the round trip of the refusal is longer than the second between the windows."""
    rest = times.rx1_delay - times.lead_time - times.k - times.e - median(samples) - times.p_shift
    rest_rx2 = rest + US_PER_S - times.e - times.p2
    # Rounded up: at the result, the order is late.
    if times.rx_window == 2:
        return 0, max(0, -(-(rest + US_PER_S) // 2))
    rx1, rx2 = max(0, -(-rest // 2)), max(0, -(-rest_rx2 // 4))
    return rx1, max(rx1, rx2)


def prediction(runs: list[list[int]], delay: int, times: Times) -> list[str]:
    """One line of the output, without the delay."""

    def rates(samples: list[int]) -> list[float]:
        return [100 * count / len(samples) for count in shares(samples, delay, times)]

    together = rates([p for run in runs for p in run])
    alone = [rates(run) for run in runs]
    line = []
    for window in (0, 1):
        values = [run[window] for run in alone]
        line += [together[window], min(values), max(values)]
    return [f"{value:.1f}" for value in [*line, together[2]]]


def one_value(name: str, option: str | None, values: list[int]) -> int:
    """The option, else the median. A value that was not measured is an error, not 0."""
    if option is not None:
        return to_us(option)
    if not values:
        raise ValueError(f"the folders have no value for {name}: give it with --{name}")
    return median(values)


def print_values(runs: list[list[int]], times: Times) -> None:
    samples = [p for run in runs for p in run]
    names = ("min", "5 %", "50 %", "95 %", "max")
    numbers = [f"{name} {value / 1000:.3f}" for name, value in zip(names, five_numbers(samples), strict=True)]
    print(f"{len(runs)} runs, {len(samples)} values of p", file=sys.stderr)
    print(f"p in ms: {', '.join(numbers)}", file=sys.stderr)
    print(f"e {times.e / 1000:.3f} ms, p2 {times.p2 / 1000:.3f} ms, k {times.k / 1000:.3f} ms", file=sys.stderr)
    alone = [half_delays_us(run, times) for run in runs]
    for window, limit in enumerate(half_delays_us(samples, times)):
        if times.rx_window == 2 and window == 0:
            continue
        values = [limits[window] / 1000 for limits in alone]
        print(
            f"RX{window + 1}: fewer than 50 % in time from {limit / 1000:.3f} ms "
            f"({min(values):.3f} to {max(values):.3f})",
            file=sys.stderr,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Predicted losses for each delay of the network")
    parser.add_argument("folders", nargs="+", type=pathlib.Path, metavar="FOLDER")
    parser.add_argument("-m", "--lead-time", default="42.5", help="lead time of the gateway in ms (default: 42.5)")
    parser.add_argument("-R", "--rx1-delay", type=int, default=1, help="delay of the window RX1 in s (default: 1)")
    parser.add_argument("--rx-window", type=int, choices=(0, 2), default=0, help="0: RX1, then RX2 (default). 2: only RX2")
    parser.add_argument("--p-shift", default="0", metavar="MS", help="another waiting time of the server: added to each p")
    parser.add_argument("--delays", nargs="+", default=["0:1000:50"], metavar="START:STOP:STEP",
                        help="delays in one direction, in ms (default: 0:1000:50)")  # fmt: skip
    for name in ("e", "p2", "k"):
        parser.add_argument(f"--{name}", metavar="MS", help=f"use this value of {name}, and not the median")
    args = parser.parse_args()

    try:
        measured = Measured()
        for folder in args.folders:
            paths = sorted(folder.glob("*.json"))
            if not paths:
                raise ValueError(f"no run in {folder}")
            for path in paths:
                measured.add(path)
        times = Times(
            e=one_value("e", args.e, measured.e),
            p2=one_value("p2", args.p2, measured.p2),
            k=one_value("k", args.k, measured.k),
            lead_time=to_us(args.lead_time),
            rx1_delay=args.rx1_delay * US_PER_S,
            rx_window=args.rx_window,
            p_shift=to_us(args.p_shift),
        )
        delays = delays_us(args.delays)
    except (OSError, ValueError, KeyError) as exc:
        print(f"model.py: error: {exc}", file=sys.stderr)
        return 2

    writer = csv.writer(sys.stdout, lineterminator="\n")
    names = [f"{window}{part}_pct" for window in ("rx1", "rx2") for part in ("", "_low", "_high")]
    writer.writerow(["delay_ms", *names, "lost_pct"])
    for delay in delays:
        writer.writerow([f"{delay / 1000:.3f}".rstrip("0").rstrip("."), *prediction(measured.p, delay, times)])
    print_values(measured.p, times)
    return 0


if __name__ == "__main__":
    sys.exit(main())
