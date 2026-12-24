#!/usr/bin/env python3
"""model.py - prediction of the losses for a delay of the network, from measured values.

An uplink leaves the gateway at 0. The network has the delay d in each direction,
and the server needs the time p. So the order for RX1 arrives at 2 d + p. The
gateway refuses it if it is late. The refusal goes to the server (d), the bridge
sends the order for RX2 after the time p2, and this order needs d again: it
arrives at 4 d + p + p2. The gateway needs the time m before a transmission:

  RX1   if 2 d + p + m < R
  RX2   else, if 4 d + p + p2 + m < R + 1 s
  lost  else

p is not one number: each measured value of p gives one result, and the output is
the part of the values with each result. All calculations use whole microseconds.
"""

import argparse
import csv
import decimal
import pathlib
import sys

US_PER_S = 10**6


def to_us(text: str) -> int:
    """Milliseconds with up to 3 decimals."""
    try:
        value = decimal.Decimal(text) * 1000
        whole = int(value)
    except (decimal.InvalidOperation, ValueError, OverflowError) as exc:
        raise ValueError(f"not a number of milliseconds: '{text}'") from exc
    if whole != value:
        raise ValueError(f"more than 3 decimals: '{text}'")
    return whole


def p_samples_us(rows: list[dict], round_trip_us: int) -> list[int]:
    """p of each uplink with an order for RX1. rows: the CSV file of the tool."""
    return [to_us(row["rx1_arrival_ms"]) - round_trip_us for row in rows if row["rx1_arrival_ms"]]


def delays_us(ranges: list[str]) -> list[int]:
    """Each range is START:STOP:STEP in ms, with STOP included. Sorted, each value one time."""
    delays = set()
    for text in ranges:
        parts = [to_us(part) for part in text.split(":")]
        if len(parts) != 3 or not 0 <= parts[0] <= parts[1] or parts[2] <= 0:
            raise ValueError(f"not START:STOP:STEP: '{text}'")
        delays.update(range(parts[0], parts[1] + 1, parts[2]))
    return sorted(delays)


def shares(samples: list[int], delay: int, p2: int, lead_time: int, rx1_delay: int) -> tuple[int, int, int]:
    """Number of samples with the result RX1, RX2 and lost. All times in microseconds."""
    rx1 = rx2 = 0
    for p in samples:
        if 2 * delay + p + lead_time < rx1_delay:
            rx1 += 1
        elif 4 * delay + p + p2 + lead_time < rx1_delay + US_PER_S:
            rx2 += 1
    return rx1, rx2, len(samples) - rx1 - rx2


def half_delays_us(samples: list[int], p2: int, lead_time: int, rx1_delay: int) -> tuple[int, int]:
    """The first delays where fewer than half of the orders for RX1, then for RX2, arrive in time."""
    # From this value on, at least half of the samples are too late.
    middle = sorted(samples)[(len(samples) + 1) // 2 - 1]
    time_rx1 = rx1_delay - lead_time - middle
    time_rx2 = rx1_delay + US_PER_S - lead_time - middle - p2
    # Rounded up: at the result, the order is late.
    return max(0, -(-time_rx1 // 2)), max(0, -(-time_rx2 // 4))


def main() -> int:
    parser = argparse.ArgumentParser(description="Predicted losses for each delay of the network")
    parser.add_argument("--p", required=True, type=pathlib.Path, metavar="FILE.tool.csv", help="CSV file of the tool")
    parser.add_argument("--round-trip", required=True, help="measured round trip of that run, in ms")
    parser.add_argument("--p2", required=True, help="time of the bridge between a refusal and the next order, in ms")
    parser.add_argument("-m", "--lead-time", default="42.5", help="lead time of the gateway in ms (default: 42.5)")
    parser.add_argument("-R", "--rx1-delay", type=int, default=1, help="delay of the window RX1 in s (default: 1)")
    parser.add_argument("--delays", nargs="+", default=["0:1000:50"], metavar="START:STOP:STEP",
                        help="delays in one direction, in ms (default: 0:1000:50)")  # fmt: skip
    args = parser.parse_args()

    try:
        with args.p.open(newline="", encoding="ascii") as handle:
            samples = p_samples_us(list(csv.DictReader(handle)), to_us(args.round_trip))
        delays = delays_us(args.delays)
        times = (to_us(args.p2), to_us(args.lead_time), args.rx1_delay * US_PER_S)
        if not samples:
            raise ValueError(f"{args.p} has no order for RX1")
    except (OSError, ValueError, KeyError) as exc:
        print(f"model.py: error: {exc}", file=sys.stderr)
        return 2

    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["delay_ms", "rx1_pct", "rx2_pct", "lost_pct"])
    for delay in delays:
        percents = [f"{100 * count / len(samples):.1f}" for count in shares(samples, delay, *times)]
        writer.writerow([f"{delay / 1000:g}", *percents])
    rx1, rx2 = half_delays_us(samples, *times)
    print(f"{len(samples)} values of p", file=sys.stderr)
    print(f"RX1: fewer than 50 % of the orders in time from {rx1 / 1000:.3f} ms", file=sys.stderr)
    print(f"RX2: fewer than 50 % of the orders in time from {rx2 / 1000:.3f} ms", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
