#!/usr/bin/env python3
"""model.py - prediction of the losses for a delay of the network, from measured values.

Usage: model.py FOLDER... [--until DATE] [-m 42.5] [-R 1] [--rx-window 0] [--p-shift 0] [--delays START:STOP:STEP ...]
                [--second-delay MS --choice slow|random|priority] [--delay-down MS] [--jitter MS] [--bridge gateway]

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

Other links (experiments E11 to E14). In each line, "2 d" is the uplink and the first order, and the other
"2 d" the refusal and the second order:

  --delay-down     another delay from the server to the gateway: d + down, and d + down.
  --second-delay   a second gateway receives the same frame, with the slower link s. The server starts when the
                   first copy arrives. If it takes the slow gateway: d + s, and 2 s. A copy that comes 200 ms or
                   more after the first one is not in the collection, so the server takes the fast gateway.
                   --choice: the server takes the slow one ("slow", it has the better signal), one of the two
                   by chance ("random"), or by chance with the weights 100 and 1 ("priority").
  --jitter         each datagram has its own delay, with a normal distribution around d. The rates are then
                   probabilities, calculated exactly for each value of p.
  --bridge         the bridge runs on the gateway: 2 d as before, then 0, because the refusal does not cross the link.

p is not one number: each measured value of p gives one result, and the output is
the part of the values with each result. p2, e and k are medians. The interval is
the same calculation with the values of p of each run alone: the lowest and the
highest rate. With --choice random, --choice priority or --jitter, the result of a run
is also a matter of chance, so the interval is another one: it contains the result of
five runs of 50 uplinks together in 95 % of the cases (simulated campaigns, with runs of
the folders). The model has no loss of datagrams and no busy radio, and it assumes
that p does not depend on d. All calculations use whole microseconds.

With --until, only the runs that started before this moment count, for example 2026-12-27T06:00:00Z. A
prediction from the first runs of a campaign then stays the same when the campaign gets more runs.

--server tts: The Things Stack (experiment E17), with the runs of e0-tts. This server measures the round trip
A = 2 d + e of the gateway, and it chooses one window. There is no second order after a refusal:

  RX1       if R - p >= A / 2 + 32.5 ms, and the gateway accepts it if A + p + k + m < R
  RX2       else, if R + 1 s - p >= A / 2 + 32.5 ms, and the gateway accepts it if A + p + k + m < R + 1 s
  no order  else
  lost      if the gateway does not accept the order

With --full-rtt, the server does not divide the round trip by two (experiment E19): A in the place of A / 2. The gateway is the same.

The interval is that of a campaign, as above. In each simulated campaign all the values of p also move together,
by -5 to +5 ms. The last column: the uplinks that are lost, and an order for RX2 was possible.
"""

import argparse
import bisect
import csv
import dataclasses
import json
import pathlib
import random
import re
import statistics
import sys

from measures import five_numbers, lead_differences_us, median, p2_samples_us, p_samples_us, read_csv, to_us

US_PER_S = 10**6
DEDUPLICATION_US = 200_000  # the default setting of the server
# The part of the answers that goes to the slow gateway.
SLOW_PART = {"slow": 1, "random": 1 / 2, "priority": 1 / 101}
NORMAL = statistics.NormalDist()
PARTS = 200  # of the numerical integration
RUNS, UPLINKS, CAMPAIGNS, SEED = 5, 50, 10_000, 20261225  # of the simulated campaigns
SECOND = "tts"
SECOND_MARGIN_US = 32_500  # the time that this server keeps for the gateway
SECOND_SHIFT_US = 5_000  # of p, from one campaign to another
SECOND_RESULTS = ("rx1", "rx2", "lost", "no_order")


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
    delay_down: int | None = None  # from the server to the gateway. None: the same as the other direction
    second_delay: int | None = None  # of the link of a second gateway, which is slower
    choice: str = ""  # of the gateway: one of SLOW_PART
    jitter: int = 0  # standard deviation of the delay of each datagram
    bridge_on_gateway: bool = False
    full_rtt: bool = False  # the second server compares with the complete round trip


class Measured:
    """The values of all the runs of one server: empty for ChirpStack, or SECOND."""

    def __init__(self, server: str = "") -> None:
        self.server = server
        self.p: list[list[int]] = []  # one list for each run
        self.e: list[int] = []
        self.p2: list[int] = []
        self.k: list[int] = []

    def add(self, path: pathlib.Path) -> None:
        """path: NAME.json. The file NAME.gateway.csv is not necessary."""
        env = json.loads(path.read_text(encoding="utf-8"))
        if env.get("server", "") != self.server:
            raise ValueError(f"{path}: a run of the other server")
        round_trip = to_us(str(env["round_trip_ms"]["avg"]))
        tool = read_csv(path.with_name(path.stem + ".tool.csv"))
        p = p_samples_us(tool, round_trip, 0 if self.server == SECOND else 1)
        if not p:
            raise ValueError(f"{path}: no order {'' if self.server == SECOND else 'for RX1'}".rstrip())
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


def measured_runs(folders: list[pathlib.Path], until: str = "", server: str = "") -> Measured:
    """The values of the runs of these folders. until: only the runs that started before, as in the date of RUN.json."""
    if until and not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", until):
        raise ValueError(f"not a moment like 2026-12-27T06:00:00Z: '{until}'")
    measured = Measured(server)
    for folder in folders:
        paths = sorted(folder.glob("*.json"))
        if until:
            paths = [path for path in paths if json.loads(path.read_text(encoding="utf-8"))["date"] < until]
        if not paths:
            raise ValueError(f"no run in {folder}{f' before {until}' if until else ''}")
        for path in paths:
            measured.add(path)
    return measured


def delays_us(ranges: list[str]) -> list[int]:
    """Each range is START:STOP:STEP in ms, with STOP included. Sorted, each value one time."""
    delays = set()
    for text in ranges:
        parts = [to_us(part) for part in text.split(":")]
        if len(parts) != 3 or not 0 <= parts[0] <= parts[1] or parts[2] <= 0:
            raise ValueError(f"not START:STOP:STEP: '{text}'")
        delays.update(range(parts[0], parts[1] + 1, parts[2]))
    return sorted(delays)


def links(delay: int, times: Times) -> list[tuple[float, int, int]]:
    """For each gateway that can get the answer: the part of the answers, the time in the network of the uplink
    and the first order, and the time in the network of the refusal and the second order."""
    down = delay if times.delay_down is None else times.delay_down
    first = delay + down + times.e
    fast = (1, first, 0 if times.bridge_on_gateway else first)
    if times.second_delay is None:
        return [fast]
    if times.second_delay <= delay or times.jitter or times.delay_down is not None or times.bridge_on_gateway:
        raise ValueError("the second gateway must have the slower link, with one constant delay in the two directions")
    if times.second_delay - delay >= DEDUPLICATION_US:
        return [fast]
    slow = SLOW_PART[times.choice]
    return [(1 - slow, *fast[1:]), (slow, delay + times.second_delay + times.e, 2 * times.second_delay + times.e)]


def random_rates(rest: int, rest_rx2: int, jitter: int) -> tuple[float, float]:
    """Probabilities of RX1 and RX2. rest: the time that the first two datagrams can lose. rest_rx2: all four.
    The sum of two delays has a normal distribution too. RX2 is an integral over the time of the first two."""
    sigma = jitter * 2**0.5
    begin, end = max(rest / sigma, -8.0), 8.0
    if begin >= end:
        return 1.0, 0.0
    step = (end - begin) / PARTS
    total = 0.0
    for index in range(PARTS + 1):  # rule of Simpson
        x = begin + index * step
        weight = 1 if index in (0, PARTS) else 4 if index % 2 else 2
        total += weight * NORMAL.pdf(x) * NORMAL.cdf(rest_rx2 / sigma - x)
    return NORMAL.cdf(rest / sigma), total * step / 3


def shares(samples: list[int], delay: int, times: Times) -> tuple[float, float, float]:
    """Number of samples with the result RX1, RX2 and lost. With a choice by chance, or random delays, each
    sample gives a part to each result."""
    gateway = times.lead_time + times.k
    rx1 = rx2 = 0
    for part, first, second in links(delay, times):
        for sample in samples:
            rest = times.rx1_delay - first - sample - times.p_shift - gateway
            rest_rx2 = rest + US_PER_S - second - times.p2
            if times.rx_window == 2:
                rx2 += part * (rest + US_PER_S > 0)
            elif times.jitter:
                rates = random_rates(rest, rest_rx2, times.jitter)
                rx1 += part * rates[0]
                rx2 += part * rates[1]
            elif rest > 0:
                rx1 += part
            elif rest_rx2 > 0:
                rx2 += part
    return rx1, rx2, len(samples) - rx1 - rx2


def half_delays_us(samples: list[int], times: Times) -> tuple[int, int]:
    """The first delay where fewer than half of the uplinks get their order in time for RX1, and
    the first one where fewer than half get it in time for RX1 or RX2. With R of 2 s or more,
    the two are equal: the round trip of the refusal is longer than the second between the windows."""
    rest = times.rx1_delay - times.lead_time - times.k - times.e - median(samples) - times.p_shift
    rest_rx2 = rest + US_PER_S - times.p2
    # Rounded up: at the result, the order is late.
    if times.rx_window == 2:
        return 0, max(0, -(-(rest + US_PER_S) // 2))
    rx1 = max(0, -(-rest // 2))
    # The refusal and the second order cross the link too, except if the bridge is on the gateway.
    rx2 = max(0, -(-rest_rx2 // 2) if times.bridge_on_gateway else -(-(rest_rx2 - times.e) // 4))
    return rx1, max(rx1, rx2)


def campaign_ranges(rates: list[list[float]]) -> list[tuple[float, float]]:
    """rates: the three rates in percent of each run. For each result, the range that contains the rate of a campaign
    in 95 % of the cases: five of these runs by chance, and in each one 50 uplinks with these rates."""
    generator = random.Random(SEED)
    found: list[list[float]] = [[], [], []]
    for _ in range(CAMPAIGNS):
        results = []
        for weights in generator.choices(rates, k=RUNS):
            results += generator.choices(range(3), [max(0.0, weight) for weight in weights], k=UPLINKS)
        for result, values in enumerate(found):
            values.append(100 * results.count(result) / len(results))
    for values in found:
        values.sort()
    return [(values[round(0.025 * (CAMPAIGNS - 1))], values[round(0.975 * (CAMPAIGNS - 1))]) for values in found]


def prediction(runs: list[list[int]], delay: int, times: Times, of_a_campaign: bool | None = None) -> list[str]:
    """One line of the output, without the delay. of_a_campaign: the kind of the interval. Without it, the interval of a
    run, and none for LOST (the form of the older tables)."""

    def rates(samples: list[int]) -> list[float]:
        return [100 * count / len(samples) for count in shares(samples, delay, times)]

    together = rates([p for run in runs for p in run])
    alone = [rates(run) for run in runs]
    ranges = campaign_ranges(alone) if of_a_campaign else [(min(values), max(values)) for values in zip(*alone, strict=True)]
    line = [value for result in range(3) for value in (together[result], *ranges[result])]
    return [f"{abs(value):.1f}" for value in (line[:7] if of_a_campaign is None else line)]


def second_shares(ordered: list[int], delay: int, times: Times) -> tuple[int, int, int, int, int]:
    """The second server. ordered: values of p, sorted. The number of them with the result RX1, RX2, lost and no order,
    and the part of the lost ones that had time for RX2."""
    network = 2 * delay + times.e
    # The largest p for each condition. The time is whole microseconds, so "less than" is 1 us less.
    server = (2 * (times.rx1_delay - SECOND_MARGIN_US) - (2 if times.full_rtt else 1) * network) // 2
    gateway = times.rx1_delay - network - times.k - times.lead_time - 1
    limits = (server, server + US_PER_S, gateway, gateway + US_PER_S)
    chosen, any_order, in_rx1, in_rx2 = (bisect.bisect_right(ordered, value) for value in limits)
    rx1 = min(chosen, in_rx1)
    rx2 = max(0, min(any_order, in_rx2) - chosen)
    return rx1, rx2, any_order - rx1 - rx2, len(ordered) - any_order, max(0, min(chosen, in_rx2) - in_rx1)


def second_limits_us(samples: list[int], times: Times) -> tuple[int, int, int]:
    """The first delay where the median of p is too late for RX1, where the server takes RX2, and where the median is
    too late for RX2. Correct for R = 1 s: with 2 s or more, RX2 ends before the server takes it."""
    rest = times.rx1_delay - median(samples)
    end = rest - times.lead_time - times.k - times.e
    return -(-end // 2), (2 * (rest - SECOND_MARGIN_US) - times.e) // 2 + 1, -(-(end + US_PER_S) // 2)


def second_campaigns(runs: list[list[int]]) -> list[list[int]]:
    """The sorted values of p of each simulated campaign: five of the runs by chance, 50 uplinks of each one, and one
    change of p for all of them."""
    generator = random.Random(SEED)
    found = []
    for _ in range(CAMPAIGNS):
        shift = generator.randint(-SECOND_SHIFT_US, SECOND_SHIFT_US)
        chosen = generator.choices(runs, k=RUNS)
        found.append(sorted(p + shift for run in chosen for p in generator.choices(run, k=UPLINKS)))
    return found


def range_of(values: list) -> tuple:
    """The range that contains 95 % of them."""
    ordered = sorted(values)
    return ordered[round(0.025 * (len(ordered) - 1))], ordered[round(0.975 * (len(ordered) - 1))]


def second_prediction(runs: list[list[int]], delays: list[int], times: Times) -> list[dict]:
    """One line for each delay."""
    together = sorted(p for run in runs for p in run)
    campaigns = second_campaigns(runs)
    lines = []
    for delay in delays:
        *counts, possible = second_shares(together, delay, times)
        results = [second_shares(campaign, delay, times) for campaign in campaigns]
        line = {"delay_ms": f"{delay / 1000:.3f}".rstrip("0").rstrip(".")}
        for index, name in enumerate(SECOND_RESULTS):
            values = (counts[index] / len(together), *(value / (RUNS * UPLINKS) for value in range_of([result[index] for result in results])))
            line |= {f"{name}{end}_pct": f"{100 * value:.1f}" for end, value in zip(("", "_low", "_high"), values, strict=True)}
        lines.append(line | {"lost_rx2_possible_pct": f"{100 * possible / len(together):.1f}"})
    return lines


def one_value(name: str, option: str | None, values: list[int]) -> int:
    """The option, else the median. A value that was not measured is an error, not 0."""
    if option is not None:
        return to_us(option)
    if not values:
        raise ValueError(f"the folders have no value for {name}: give it with --{name}")
    return median(values)


def print_values(runs: list[list[int]], times: Times, server: str = "") -> None:
    samples = [p for run in runs for p in run]
    names = ("min", "5 %", "50 %", "95 %", "max")
    numbers = [f"{name} {value / 1000:.3f}" for name, value in zip(names, five_numbers(samples), strict=True)]
    print(f"{len(runs)} runs, {len(samples)} values of p", file=sys.stderr)
    print(f"p in ms: {', '.join(numbers)}", file=sys.stderr)
    if server == SECOND:
        print(f"e {times.e / 1000:.3f} ms, k {times.k / 1000:.3f} ms", file=sys.stderr)
        return
    print(f"e {times.e / 1000:.3f} ms, p2 {times.p2 / 1000:.3f} ms, k {times.k / 1000:.3f} ms", file=sys.stderr)
    if times.jitter or (times.second_delay, times.delay_down) != (None, None):
        return  # one delay is not enough to give the limit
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
    parser.add_argument("--until", default="", metavar="DATE", help="only the runs that started before this moment")
    parser.add_argument("-m", "--lead-time", default="42.5", help="lead time of the gateway in ms (default: 42.5)")
    parser.add_argument("-R", "--rx1-delay", type=int, default=1, help="delay of the window RX1 in s (default: 1)")
    parser.add_argument("--rx-window", type=int, choices=(0, 2), default=0, help="0: RX1, then RX2 (default). 2: only RX2")
    parser.add_argument("--p-shift", default="0", metavar="MS", help="another waiting time of the server: added to each p")
    parser.add_argument("--delays", nargs="+", default=["0:1000:50"], metavar="START:STOP:STEP",
                        help="delays in one direction, in ms (default: 0:1000:50)")  # fmt: skip
    for name in ("e", "p2", "k"):
        parser.add_argument(f"--{name}", metavar="MS", help=f"use this value of {name}, and not the median")
    parser.add_argument("--second-delay", metavar="MS", help="delay of a second gateway, which is slower. With --choice")
    parser.add_argument("--choice", choices=(*SLOW_PART, "alone"),
                        help="the gateway that gets the answer. alone: no second gateway, in the same table")  # fmt: skip
    parser.add_argument("--delay-down", metavar="MS", help="delay from the server to the gateway (default: the same)")
    parser.add_argument("--jitter", metavar="MS", help="standard deviation of the delay of each datagram")
    parser.add_argument("--bridge", choices=("gateway",), help="the bridge runs on the gateway, not next to the server")
    parser.add_argument("--server", choices=(SECOND,), help="The Things Stack, and not ChirpStack. Only with -m, -R, --delays, --e, --k and --full-rtt")
    parser.add_argument("--full-rtt", action="store_true", help="only with --server: the server without the division by two (E19)")
    args = parser.parse_args()
    if args.full_rtt and not args.server:
        parser.error("--full-rtt: only with --server")
    if args.server and (args.rx_window, args.p_shift, args.p2, args.second_delay, args.choice, args.delay_down, args.jitter, args.bridge) \
            != (0, "0", None, None, None, None, None, None):  # fmt: skip
        parser.error("--server: only with -m, -R, --delays, --e, --k and --full-rtt")
    if (args.second_delay is None) != (args.choice in (None, "alone")):
        parser.error("--second-delay and --choice slow|random|priority belong together")

    try:
        measured = measured_runs(args.folders, args.until, args.server or "")
        times = Times(
            e=one_value("e", args.e, measured.e),
            p2=0 if args.server else one_value("p2", args.p2, measured.p2),
            k=one_value("k", args.k, measured.k),
            lead_time=to_us(args.lead_time),
            rx1_delay=args.rx1_delay * US_PER_S,
            rx_window=args.rx_window,
            p_shift=to_us(args.p_shift),
            delay_down=None if args.delay_down is None else to_us(args.delay_down),
            second_delay=None if args.second_delay is None else to_us(args.second_delay),
            choice=args.choice or "",
            jitter=to_us(args.jitter or "0"),
            bridge_on_gateway=args.bridge is not None,
            full_rtt=args.full_rtt,
        )
        delays = delays_us(args.delays)
        if args.server:
            rows = second_prediction(measured.p, delays, times)
            table = csv.DictWriter(sys.stdout, list(rows[0]), lineterminator="\n")
            table.writeheader()
            table.writerows(rows)
            print_values(measured.p, times, args.server)
            return 0
        is_older = not (args.choice or args.delay_down or args.jitter)
        of_a_campaign = None if is_older else args.choice in ("random", "priority") or bool(args.jitter)
        lines = [prediction(measured.p, delay, times, of_a_campaign) for delay in delays]
    except (OSError, ValueError, KeyError) as exc:
        print(f"model.py: error: {exc}", file=sys.stderr)
        return 2

    writer = csv.writer(sys.stdout, lineterminator="\n")
    names = [f"{window}{part}_pct" for window in ("rx1", "rx2") for part in ("", "_low", "_high")]
    setting = {}  # the columns after the delay
    if args.choice:
        setting |= {"second_delay_ms": args.second_delay or "", "choice": args.choice}
    if args.delay_down:
        setting["delay_down_ms"] = args.delay_down
    if args.jitter:
        setting["jitter_ms"] = args.jitter
    writer.writerow(["delay_up_ms" if args.delay_down else "delay_ms", *setting, *names, "lost_pct",
                     *([] if is_older else ["lost_low_pct", "lost_high_pct"])])  # fmt: skip
    for delay, line in zip(delays, lines, strict=True):
        writer.writerow([f"{delay / 1000:.3f}".rstrip("0").rstrip("."), *setting.values(), *line])
    print_values(measured.p, times)
    return 0


if __name__ == "__main__":
    sys.exit(main())
