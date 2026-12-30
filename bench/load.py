#!/usr/bin/env python3
"""load.py - simulation: how many acknowledgements leave the antenna when several devices send?

Usage: load.py FOLDER... [--p2 MS] [--runs 40] [--curves | --half-duplex | --pairs]
  FOLDER         runs with the measured times of the server, for example data/e0/runs
  --curves       more numbers of devices, for the lines of the figure
  --half-duplex  the gateway hears nothing while it transmits, like a real one (experiment E15)
  --pairs        each measured run of E3, E8 and E15 against simulated runs that send at the same moments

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

With --half-duplex, an uplink is not received if a part of it is on the air during a frame
of the gateway. Then the server does not see it, and there is no order.

Output, one line for each setting: the part of the uplinks with an accepted order, the
part whose order is transmitted, the range that contains the mean of five runs in 95 %
of the cases, and the part of the time that the radio transmits. With --half-duplex also
the part that is not received, and a range for each part. All the uplinks of the devices count.

With --pairs, one line for each setting and each part: the measured mean, the simulated one, and the
mean difference of the runs with its interval at 95 % (Student). This comparison came after the runs.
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
from model import measured_runs, one_value
from semtech_queue import LOOK_PERIOD_US, SemtechQueue

US_PER_S = 10**6
ACK_BYTES = 12
UPLINK_BYTES = 21  # a confirmed uplink of refsim.py: 56.6 ms on air at SF7
PERIOD_S = 20.0
SPACING_S = 10.0  # smallest time between two uplinks of one device
DURATION_S = 300
RX1_SF = 7
STUDENT_OF_FIVE = 2.776  # five runs of each setting


@dataclasses.dataclass(frozen=True)
class Setting:
    rx_window: int  # of ChirpStack. 0: RX1, then RX2 after a refusal. 1: only RX1. 2: only RX2
    rx2_sf: int
    devices: int
    delay_ms: int
    half_duplex: bool = False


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

HALF_DUPLEX = [
    Setting(0, factor, devices, delay, True) for factor in (12, 9) for delay in (100, 380) for devices in (10, 50)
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


def overlaps(frame: tuple[int, int, int], begin: int, end: int) -> bool:
    return frame[0] < end and frame[1] > begin


def simulate(setting: Setting, times: Times, seed: int, draw: int | None = None) -> tuple[float, ...]:
    """Percent of the uplinks with an accepted order and with a transmitted one, and of the time on air.
    If the gateway is half-duplex, also of the uplinks that it does not receive. With `draw`, the seed gives only
    the moments of the uplinks, and this number gives the values of p."""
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
    frame = before = (0, 0, -1)  # the last two frames of the radio: start, end, uplink
    uplink_airtime = lora_airtime_us(RX1_SF, 125, UPLINK_BYTES, True, 1)
    deaf = 0
    looking = False

    uplinks = uplink_times(setting.devices, generator)
    if draw is not None:
        generator = random.Random(f"p {draw}")
    number = itertools.count()  # two events at the same time stay in the order of their creation
    arrivals = [time + round_trip + generator.choice(times.p) + times.k for time in uplinks]
    if setting.half_duplex:  # the end of each uplink. A frame that starts before this moment cannot change any more
        events = [(time, next(number), uplink, -1) for uplink, time in enumerate(uplinks)]
    else:
        events = [(arrival, next(number), uplink, 0) for uplink, arrival in enumerate(arrivals)]
    heapq.heapify(events)
    while events:
        now, _, uplink, index = heapq.heappop(events)
        if index < 0:
            if any(overlaps(sent, now - uplink_airtime, now) for sent in (before, frame)):
                deaf += 1
            else:
                heapq.heappush(events, (arrivals[uplink], next(number), uplink, 0))
            continue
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
                else:
                    before = frame
                frame = (start, start + airtimes[window], uplink)
                transmitted.add(uplink)
                on_air += airtimes[window]
        looking = bool(waiting)
        if looking:
            heapq.heappush(events, (now + LOOK_PERIOD_US, next(number), -1, 0))
    count = len(uplinks) / 100
    result = len(accepted) / count, len(transmitted) / count, 100 * on_air / (DURATION_S * US_PER_S)
    return (*result, deaf / count) if setting.half_duplex else result


def line(setting: Setting, times: Times, runs: int) -> dict:
    results = [simulate(setting, times, seed) for seed in range(runs)]
    accepted, transmitted, on_air, *deaf = (statistics.mean(values) for values in zip(*results, strict=True))

    def limits(mean: float, column: int) -> tuple[str, str]:
        half = 1.96 * statistics.stdev(result[column] for result in results) / 5**0.5
        return f"{max(0.0, mean - half):.1f}", f"{min(100.0, mean + half):.1f}"

    names = ("rx_window", "rx2_sf", "devices", "delay_ms")
    first = {name: getattr(setting, name) for name in names}
    if deaf:
        first["not_received_pct"] = f"{deaf[0]:.1f}"
        first["not_received_low_pct"], first["not_received_high_pct"] = limits(deaf[0], 3)
    low, high = limits(transmitted, 1)
    prefix = "transmitted_" if deaf else ""  # with one range, its name was short
    accepted_range = dict(zip(("accepted_low_pct", "accepted_high_pct"), limits(accepted, 0), strict=True)) if deaf else {}
    return {
        **first,
        "accepted_pct": f"{accepted:.1f}",
        **accepted_range,
        "transmitted_pct": f"{transmitted:.1f}",
        f"{prefix}low_pct": low,
        f"{prefix}high_pct": high,
        "on_air_pct": f"{on_air:.1f}",
    }


def pairs(data: pathlib.Path, times: Times, draws: int) -> list[dict]:
    """Each run of the three campaigns against the simulation of the same moments. The seed of a run is its repetition, and refsim.py
    draws the moments as uplink_times() does. So only p, the queue and the radio can make a difference."""
    lines = []
    for name in ("e3", "e8", "e15"):
        groups: dict[Setting, list[dict]] = {}
        with (data / name / "runs.csv").open(newline="", encoding="ascii") as handle:
            for run in csv.DictReader(handle):
                window, factor = int(run["rx_window"] or 0), int(run["rx2_sf"] or 12)
                setting = Setting(window, factor, int(run["devices"]), int(run["delay_ms"]), name == "e15")
                groups.setdefault(setting, []).append(run)
        for setting, runs in sorted(groups.items(), key=lambda item: dataclasses.astuple(item[0])):
            parts = {"accepted": 0, "transmitted": 1} | ({"not_received": 3} if setting.half_duplex else {})
            measured, simulated = {part: [] for part in parts}, {part: [] for part in parts}
            for run in runs:
                counts = {"accepted": int(run["RX1"]) + int(run["RX2"]), "transmitted": int(run["sent"])}
                counts["not_received"] = int(run["not_received"] or 0)
                results = [simulate(setting, times, int(run["repetition"]), draw) for draw in range(draws)]
                for part, column in parts.items():
                    measured[part].append(100 * counts[part] / int(run["uplinks"]))
                    simulated[part].append(statistics.mean(result[column] for result in results))
            for part in parts:
                differences = [a - b for a, b in zip(measured[part], simulated[part], strict=True)]
                half = STUDENT_OF_FIVE * statistics.stdev(differences) / len(differences) ** 0.5
                lines.append(
                    {
                        "experiment": name,
                        **{column: getattr(setting, column) for column in ("rx_window", "rx2_sf", "devices", "delay_ms")},
                        "runs": len(runs),
                        "quantity": part,
                        "measured_pct": f"{statistics.mean(measured[part]):.2f}",
                        "simulated_pct": f"{statistics.mean(simulated[part]):.2f}",
                        "difference_points": f"{statistics.mean(differences):.2f}",
                        "interval_points": f"{half:.2f}",
                    }
                )
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulated acknowledgements for several devices")
    parser.add_argument("folders", nargs="+", type=pathlib.Path, metavar="FOLDER")
    parser.add_argument("--until", default="", metavar="DATE", help="only the runs that started before this moment, as in model.py")
    parser.add_argument("--p2", metavar="MS", help="use this value of p2, and not the median")
    parser.add_argument("--runs", type=int, default=40, help="simulated runs of each setting, 2 or more (default: 40)")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--curves", action="store_true", help="the settings of the lines of the figure")
    choice.add_argument("--half-duplex", action="store_true", help="the gateway hears nothing while it transmits")
    choice.add_argument("--pairs", action="store_true", help="the runs of E3, E8 and E15 against simulated runs with the same moments")
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"), help="with --pairs: the folder of the campaigns")
    args = parser.parse_args()
    if args.runs < 2:
        parser.error("--runs must be 2 or more")

    # The original code writes each refusal on the standard output: only the result goes there.
    output = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="ascii")
    with open(os.devnull, "w", encoding="ascii") as nothing:
        os.dup2(nothing.fileno(), sys.stdout.fileno())
    try:
        measured = measured_runs(args.folders, args.until)
        times = Times(
            p=[p for run in measured.p for p in run],
            e=one_value("e", None, measured.e),
            p2=one_value("p2", args.p2, measured.p2),
            k=one_value("k", None, measured.k),
        )
        settings = CURVES if args.curves else HALF_DUPLEX if args.half_duplex else SETTINGS
        lines = pairs(args.data, times, args.runs) if args.pairs else [line(setting, times, args.runs) for setting in settings]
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
