#!/usr/bin/env python3
"""load.py - simulation: how many acknowledgements leave the antenna when several devices send?

Usage: load.py FOLDER... [--p2 MS] [--runs 40] [--curves]
  FOLDER    runs with the measured times of the server, for example data/e0/runs
  --curves  more numbers of devices, for the lines of the figure

Each device sends one confirmed uplink in each period of 20 s, at a random time. The
order of the server arrives after a round trip of the network and one of the measured
values of p. The queue of the gateway is the original code (semtech_queue.py). The rest
of thread_jit() of lora_pkt_fwd.c is here:

  - each 10 ms, the gateway takes the next order if it starts in less than 40 ms;
  - if the radio transmits another frame at this moment, the order is dropped;
  - if the radio waits for the start of another frame, this frame is replaced.

If the queue refuses an order, the bridge sends the one for the next window, if the
setting of the server has one. Not in the simulation: losses of the network, collisions
of the uplinks on air, and the limit of the time on air in the regulation.

Output, one line for each setting: the part of the uplinks with an accepted order, the
part whose order is transmitted, the range that contains the mean of five runs in 95 %
of the cases, and the part of the time that the radio transmits.
"""

import argparse
import csv
import dataclasses
import heapq
import itertools
import os
import pathlib
import random
import statistics
import sys

from airtime import lora_airtime_us
from model import Measured, one_value
from semtech_queue import LOOK_PERIOD_US, SemtechQueue

US_PER_S = 10**6
ACK_BYTES = 12
PERIOD_S = 20.0
SPACING_S = 10.0  # smallest time between two uplinks of one device
DURATION_S = 300
RX1_SF = 7


@dataclasses.dataclass(frozen=True)
class Setting:
    rx_window: int  # of ChirpStack. 0: RX1, then RX2 after a refusal. 1: only RX1. 2: only RX2
    rx2_sf: int
    devices: int
    delay_ms: int


SETTINGS = [
    *(Setting(0, 12, devices, delay) for delay in (100, 380) for devices in (1, 10, 50)),  # experiment E3
    *(Setting(1, 12, devices, 100) for devices in (10, 50)),  # E8: only RX1
    *(Setting(0, 9, devices, delay) for delay in (100, 380) for devices in (10, 50)),  # E8: RX2 at SF9
]
CURVES = [
    Setting(window, factor, devices, delay)
    for window, factor, delay in ((0, 12, 100), (0, 12, 380), (1, 12, 100), (0, 9, 100), (0, 9, 380))
    for devices in (1, 2, 5, 10, 15, 20, 25, 30, 40, 50)
]


@dataclasses.dataclass(frozen=True)
class Times:
    """In microseconds. p: each measured value. The others are medians."""

    p: list[int]
    e: int
    p2: int
    k: int


def uplink_times(devices: int, generator: random.Random) -> list[int]:
    """One uplink of each device in each period, at a random time, with the smallest spacing."""
    times = []
    for _ in range(devices):
        last = -SPACING_S
        for period in range(int(DURATION_S // PERIOD_S)):
            while (time := (period + generator.random()) * PERIOD_S) - last < SPACING_S:
                pass
            last = time
            times.append(round(time * US_PER_S))
    return times


def simulate(setting: Setting, times: Times, seed: int) -> tuple[float, float, float]:
    """Percent of the uplinks with an accepted order and with a transmitted one, and of the time on air."""
    generator = random.Random(seed)
    windows = {0: (1, 2), 1: (1,), 2: (2,)}[setting.rx_window]
    factors = {1: RX1_SF, 2: setting.rx2_sf}
    airtimes = {window: lora_airtime_us(factor, 125, ACK_BYTES, True, 1) for window, factor in factors.items()}
    round_trip = 2000 * setting.delay_ms + times.e
    queue = SemtechQueue()
    waiting: dict[int, list[tuple[int, int]]] = {}  # start: (uplink, window) of the orders in the queue
    accepted: set[int] = set()
    transmitted: set[int] = set()
    on_air = 0
    frame = (0, 0, -1)  # the last frame of the radio: start, end, uplink
    looking = False

    uplinks = uplink_times(setting.devices, generator)
    number = itertools.count()  # two events at the same time stay in the order of their creation
    events = [
        (time + round_trip + generator.choice(times.p) + times.k, next(number), uplink, 0)
        for uplink, time in enumerate(uplinks)
    ]
    heapq.heapify(events)
    while events:
        now, _, uplink, index = heapq.heappop(events)
        if uplink >= 0:  # an order arrives
            window = windows[index]
            start = uplinks[uplink] + window * US_PER_S
            if queue.order(now, start, factors[window], ACK_BYTES) == "NONE":
                accepted.add(uplink)
                waiting.setdefault(start % 2**32, []).append((uplink, window))
                if not looking:
                    looking = True
                    heapq.heappush(events, ((now // LOOK_PERIOD_US + 1) * LOOK_PERIOD_US, next(number), -1, 0))
            elif index + 1 < len(windows):
                heapq.heappush(events, (now + round_trip + times.p2, next(number), uplink, index + 1))
            continue
        start = queue.take(now)  # a look of thread_jit()
        if start is not None:
            uplink, window = waiting[start].pop(0)
            if not waiting[start]:
                del waiting[start]
            if not frame[0] <= now < frame[1]:
                if now < frame[0]:
                    transmitted.discard(frame[2])
                    on_air -= frame[1] - frame[0]
                frame = (start, start + airtimes[window], uplink)
                transmitted.add(uplink)
                on_air += airtimes[window]
        looking = bool(waiting)
        if looking:
            heapq.heappush(events, (now + LOOK_PERIOD_US, next(number), -1, 0))
    count = len(uplinks) / 100
    return len(accepted) / count, len(transmitted) / count, 100 * on_air / (DURATION_S * US_PER_S)


def line(setting: Setting, times: Times, runs: int) -> dict:
    results = [simulate(setting, times, seed) for seed in range(runs)]
    accepted, transmitted, on_air = (statistics.mean(values) for values in zip(*results, strict=True))
    half = 1.96 * statistics.stdev(result[1] for result in results) / 5**0.5
    return {
        **dataclasses.asdict(setting),
        "accepted_pct": f"{accepted:.1f}",
        "transmitted_pct": f"{transmitted:.1f}",
        "low_pct": f"{max(0.0, transmitted - half):.1f}",
        "high_pct": f"{min(100.0, transmitted + half):.1f}",
        "on_air_pct": f"{on_air:.1f}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulated acknowledgements for several devices")
    parser.add_argument("folders", nargs="+", type=pathlib.Path, metavar="FOLDER")
    parser.add_argument("--p2", metavar="MS", help="use this value of p2, and not the median")
    parser.add_argument("--runs", type=int, default=40, help="simulated runs of each setting, 2 or more (default: 40)")
    parser.add_argument("--curves", action="store_true", help="the settings of the lines of the figure")
    args = parser.parse_args()
    if args.runs < 2:
        parser.error("--runs must be 2 or more")

    # The original code writes each refusal on the standard output: only the result goes there.
    output = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="ascii")
    with open(os.devnull, "w", encoding="ascii") as nothing:
        os.dup2(nothing.fileno(), sys.stdout.fileno())
    try:
        measured = Measured()
        for folder in args.folders:
            for path in sorted(folder.glob("*.json")):
                measured.add(path)
        times = Times(
            p=[p for run in measured.p for p in run],
            e=one_value("e", None, measured.e),
            p2=one_value("p2", args.p2, measured.p2),
            k=one_value("k", None, measured.k),
        )
        lines = [line(setting, times, args.runs) for setting in (CURVES if args.curves else SETTINGS)]
    except (OSError, ValueError, KeyError) as exc:
        print(f"load.py: error: {exc}", file=sys.stderr)
        return 2
    with output:
        writer = csv.DictWriter(output, list(lines[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())
