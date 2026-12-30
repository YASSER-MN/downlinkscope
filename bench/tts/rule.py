#!/usr/bin/env python3
"""rule.py - how does The Things Stack choose the window of an answer? The captured traffic alone gives the rule.

Usage: bench/tts/rule.py [--data data]     reads runs.csv and runs/*.tool.csv of e17, e18 and e19, and writes data/rule.csv

This server sends one order for each uplink, for RX1 or for RX2. Its source code says (docs/spec/SPEC.md, F23 to F25): RX1 if the time
that is left until its start is at least one half of the round trip plus 32.5 ms. This program does not take these two numbers from the
code. For each order, the capture gives the window and the time that was left when the order left the server. Which rules of the form

    RX1 if   time left >= factor * round trip + constant

agree with all the orders? This program was written after the measurements, so it has no published prediction.

  1. The clock of the gateway. The server reads it from the last uplink that arrived: tmst, plus the time since its arrival (F23). So it
     is late by one direction of the link, and also by the time that this uplink waited in the gateway (F27).
  2. The time of the server for an uplink is the time between the two captures, minus the round trip of the link. Each uplink needs the
     same time until the server, so this time changes nothing here: all the moments are those of the capture.
  3. Before five round trips of a gateway, the server has another rule (F24). These orders are only counted.
  4. e17 gives the rule: a range of factors, then the constant for the factor 1/2. The two others test it. e19 must have the same
     constant with the factor 1, because its server does not divide the round trip by two. e18 has the same server and the traffic of another team.
     There, two answers can need the radio at the same moment. The server then moves the second one to RX2.

Only the standard library is necessary. Exit code: 0, 2 for an error.
"""

import argparse
import csv
import pathlib
import sys
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from measures import FIRST_UPLINKS, read_csv, to_us  # noqa: E402

FACTORS = {"e17": 0.5, "e19": 1, "e18": 0.5}  # of the source code: with full-rtt.patch, the server of e19 has the complete round trip
RX2_LATER_US = 1_000_000
LONGEST_ANSWER_US = {7: 100_000, 9: 300_000, 12: 2_300_000}  # on the radio, with MAC commands, for each spreading factor


class Order(NamedTuple):
    left_us: int  # until the start of RX1, when the order leaves the server, on the clock that the server knows
    round_trip_us: int
    rx1: bool
    first: bool  # the server does not know five round trips yet
    busy: bool  # at the start of RX1, the radio can still transmit an older answer


def signed_32(ticks: int) -> int:
    """The difference of two values of the counter tmst, which has 32 bits."""
    return (ticks + 2**31) % 2**32 - 2**31


def orders_of(run: dict, tool: list[dict]) -> list[Order]:
    """The orders of one run."""
    round_trip = to_us(run.get("round_trip_avg_ms") or run["round_trip_50_ms"])
    ticks = [int(row["tmst"]) for row in tool]
    known = [to_us(row["time_s"] + "e3") for row in tool]  # the server has the uplink
    sent, starts = {}, {}  # of each uplink with an order: when the order leaves the server, and its answer on the radio
    for index, row in enumerate(tool):
        if row["rx1_arrival_ms"] or row["rx2_arrival_ms"]:
            sent[index] = known[index] + to_us(row["rx1_arrival_ms"] or row["rx2_arrival_ms"]) - round_trip
            later, factor = (0, int(row["datr"][2:].split("BW")[0])) if row["rx1_arrival_ms"] else (RX2_LATER_US, int(run.get("rx2_sf") or 12))
            starts[index] = (ticks[index] + to_us(row["rx1_delay_s"] + "e3") + later, LONGEST_ANSWER_US[factor])
    orders = []
    for index, moment in sent.items():
        if tool[index]["complete"] != "1":
            continue
        rx1_start = ticks[index] + to_us(tool[index]["rx1_delay_s"] + "e3")
        last = max((other for other in range(len(tool)) if known[other] <= moment), key=known.__getitem__)
        older = (starts[other] for other in sent if sent[other] < moment)
        orders.append(Order(
            left_us=signed_32(rx1_start - ticks[last]) - (moment - known[last]),
            round_trip_us=round_trip,
            rx1=bool(tool[index]["rx1_arrival_ms"]),
            first=sum(other + round_trip <= moment for other in sent.values()) < FIRST_UPLINKS,
            busy=any(0 <= signed_32(rx1_start - start) < length for start, length in older),
        ))  # fmt: skip
    return orders


def constants(orders: list[Order], factor: float) -> tuple[float, float]:
    """With this factor, a constant between the two values agrees with all the orders. If the first value is the larger one: none does."""
    rest = {rx1: [order.left_us - factor * order.round_trip_us for order in orders if order.rx1 == rx1] for rx1 in (True, False)}
    return max(rest[False], default=-float("inf")), min(rest[True], default=float("inf"))


def factors(orders: list[Order]) -> tuple[float, float]:
    """For a factor between the two values, one constant agrees with all the orders. An order for RX1 and one for RX2 with a longer round
    trip give a lowest factor, and with a shorter round trip a highest one. The same round trip: nothing."""
    least: dict[int, int] = {}  # the shortest time left of the orders for RX1, for each round trip
    most: dict[int, int] = {}  # the longest one of those for RX2
    for order in orders:
        if order.rx1:
            least[order.round_trip_us] = min(order.left_us, least.get(order.round_trip_us, order.left_us))
        else:
            most[order.round_trip_us] = max(order.left_us, most.get(order.round_trip_us, order.left_us))
    low, high = -float("inf"), float("inf")
    for rx1_trip, rx1_left in least.items():
        for rx2_trip, rx2_left in most.items():
            if rx2_trip != rx1_trip:
                slope = (rx2_left - rx1_left) / (rx2_trip - rx1_trip)
                low, high = (max(low, slope), high) if rx2_trip > rx1_trip else (low, min(high, slope))
    return low, high


def line_of(name: str, orders: list[Order], constant: float | None) -> dict:
    """constant: of e17, in us. None: for e17 itself, whose orders give it."""
    factor = FACTORS[name]
    compared = [order for order in orders if not order.first]
    constant = sum(constants(compared, factor)) / 2 if constant is None else constant
    agrees = [(order.left_us >= factor * order.round_trip_us + constant) == order.rx1 for order in compared]
    moved = [not good and order.busy and not order.rx1 for good, order in zip(agrees, compared, strict=True)]
    rest = [order for order, out in zip(compared, moved, strict=True) if not out]
    texts = [f"{value / 1000:.2f}" for value in constants(rest, factor)]
    ends = ["" if abs(value) == float("inf") else f"{value:.4f}" for value in factors(rest)]
    return {
        "experiment": name, "orders": len(orders), "first": len(orders) - len(compared), "factor": factor,
        "constant_low_ms": texts[0], "constant_high_ms": texts[1], "factor_low": ends[0], "factor_high": ends[1],
        "constant_ms": f"{constant / 1000:.2f}", "as_the_rule": sum(agrees), "radio_busy": sum(moved), "other": len(compared) - sum(agrees) - sum(moved),
    }  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description="The rule of the second server, from the captured traffic")
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"))
    data = parser.parse_args().data
    lines, constant = [], None
    try:
        for name in FACTORS:
            folder = data / name
            orders = [order for run in read_csv(folder / "runs.csv") for order in orders_of(run, read_csv(folder / "runs" / f"{run['run']}.tool.csv"))]
            lines.append(line_of(name, orders, constant))
            if name == "e17":
                constant = sum(constants([order for order in orders if not order.first], FACTORS[name])) / 2
        with (data / "rule.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, lines[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(lines)
    except (OSError, ValueError, KeyError) as exc:
        print(f"rule.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    for line in lines:
        print(f"{line['experiment']}: {line['as_the_rule']} of {line['orders'] - line['first']} orders as the rule of e17 with the factor {line['factor']}, "
              f"{line['radio_busy']} moved because the radio is busy, {line['other']} other")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
