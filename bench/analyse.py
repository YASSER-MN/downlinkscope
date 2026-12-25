#!/usr/bin/env python3
"""analyse.py - compare the measured runs of an experiment with the published prediction.

Usage: analyse.py NAME [--data data]
         reads data/NAME/runs.csv and data/prediction-*.csv, writes data/NAME/points.csv
         and, for an experiment about the delay, data/NAME/limits.csv
       analyse.py --limits FOLDER --p2 MS
         the predicted limits, on the standard output (used by predict.sh). With --bridge gateway,
         those of e13, which were published later (data/prediction-limits-2.csv)

The rules are in docs/spec/SPEC.md, section 7. They and this program were published
before the first run of E1. Exit code: 0 also if a prediction is wrong, because this is
a result. 2 an error.

  Limit of a window: the delay where the rate of the runs together crosses 50 %. A rate
  can only decrease with the delay, so neighbours in the wrong order get their mean
  first. Then linear interpolation. The interval at 95 % comes from 2000 random draws of
  the runs of each delay.

Two questions about each limit are separate:
  Is the prediction right?  The limit is in the interval that the runs of e0 give.
  Is the equation right?    The time p of the server moves by some ms from one night to
  another. So the equation is calculated again with the p of the campaign itself, and
  its result must be near the measured limit (TOLERANCE_MS).
"""

import argparse
import collections
import csv
import pathlib
import random
import statistics
import sys

from measures import median, read_csv, to_us
from model import Measured, Times, half_delays_us, one_value

CLASSES = ("RX1", "RX2", "LOST", "NO_ORDER")
DRAWS = 2000
SEED = 20261224
# Of each experiment about the delay: m in ms, R in s, rx_window of ChirpStack, change of p in ms.
LIMITS = {
    "e1": ("42.5", 1, 0, 0),
    "e4": ("42.5", 5, 0, 0),
    "e5": ("32.5", 1, 0, 0),
    "e7": ("42.5", 1, 2, 0),
    "e9": ("42.5", 5, 0, 4000),
    "e10": ("42.5", 1, 0, -150),
}
# The bridge on the gateway. The same values as in LIMITS.
BRIDGE_LIMITS = {"e13": ("42.5", 1, 0, 0)}
WINDOWS = {"RX1": ("RX1",), "in_time": ("RX1", "RX2")}  # in_time: RX1 or RX2
# For the equation. The key is the change of the limit for 1 ms of p. In 300 simulated campaigns
# with the runs of e0, 97 % of the differences or more were smaller.
TOLERANCE_MS = {"-0.50": 2.5, "-0.25": 1.5}


# --- Calculations ---------------------------------------------------------


def wilson(count: int, total: int) -> tuple[float, float]:
    """The Wilson interval at 95 % of a rate, in percent."""
    z = 1.959964
    rate = count / total
    centre = rate + z * z / (2 * total)
    half = z * (rate * (1 - rate) / total + z * z / (4 * total * total)) ** 0.5
    scale = 100 / (1 + z * z / total)
    # Rounded: at 0 and at 100 %, the interval contains exactly 0 and 100.
    return round(max(0.0, (centre - half) * scale), 6), round(min(100.0, (centre + half) * scale), 6)


def decreasing(rates: list[float]) -> list[float]:
    """The nearest curve that never increases (pool adjacent violators, equal weights)."""
    blocks: list[list[float]] = []
    for rate in rates:
        blocks.append([rate, 1])
        while len(blocks) > 1 and blocks[-2][0] < blocks[-1][0]:
            value, size = blocks.pop()
            blocks[-1] = [(blocks[-1][0] * blocks[-1][1] + value * size) / (blocks[-1][1] + size), blocks[-1][1] + size]
    return [value for value, size in blocks for _ in range(size)]


def crossing(delays: list[float], rates: list[float], level: float = 50.0) -> float | None:
    """The delay where the rate crosses the level, or None if it does not cross it."""
    curve = decreasing(rates)
    for left, right, high, low in zip(delays, delays[1:], curve, curve[1:], strict=False):
        if high >= level > low:
            return left + (high - level) / (high - low) * (right - left)
    return None


def rate(runs: list[dict], classes: tuple[str, ...]) -> float:
    return 100 * sum(int(run[name]) for run in runs for name in classes) / sum(int(run["uplinks"]) for run in runs)


def limit(groups: dict[float, list[dict]], classes: tuple[str, ...]) -> tuple[float, float, float] | None:
    """The limit in ms, and its interval at 95 %."""
    delays = sorted(groups)
    value = crossing(delays, [rate(groups[delay], classes) for delay in delays])
    if value is None:
        return None
    generator = random.Random(SEED)
    draws = []
    for _ in range(DRAWS):
        rates = [rate(generator.choices(groups[delay], k=len(groups[delay])), classes) for delay in delays]
        draw = crossing(delays, rates)
        if draw is not None:
            draws.append(draw)
    draws.sort()
    return value, draws[round(0.025 * (len(draws) - 1))], draws[round(0.975 * (len(draws) - 1))]


# --- Files ----------------------------------------------------------------


def transmitted(run: dict) -> int:
    """Uplinks with an accepted order that the radio transmitted."""
    return int(run["RX1"]) + int(run["RX2"]) - int(run["radio_busy"])


def predictions(name: str, data: pathlib.Path) -> dict[tuple, dict[str, tuple[float, float, float]]]:
    """{setting: {quantity: (predicted, low, high)}}. low and high are equal if there is no interval."""
    if name in LIMITS:
        table = {}
        for row in read_csv(data / f"prediction-{name}.csv"):
            rx1, rx2 = (tuple(float(row[f"{window}{part}_pct"]) for part in ("", "_low", "_high")) for window in ("rx1", "rx2"))
            # If only one window is possible, its interval. If both are, no uplink is lost.
            both = rx1[2] > 0 and rx2[2] > 0
            in_time = (100 - float(row["lost_pct"]),) * 3 if both else max(rx1, rx2)
            table[(float(row["delay_ms"]),)] = {"RX1": rx1, "RX2": rx2, "in_time": in_time}
        return table
    if name == "e2":
        table = {}
        for loss in (0, 1, 5, 10):
            one = 1 - loss / 100  # one way of the link
            near = {"RX1": one**2, "RX2": 0, "LOST": 0, "NO_ORDER": 1 - one**2}
            far = {"RX1": 0, "RX2": one**4, "LOST": one**2 * (1 - one**2), "NO_ORDER": 1 - one**2}
            for delay, rates in ((100, near), (380, far)):
                table[(float(delay), float(loss))] = {key: (100 * value,) * 3 for key, value in rates.items()}
        return table
    table = {}
    for row in read_csv(data / "prediction-load.csv"):
        key = (float(row["delay_ms"]), int(row["devices"]), int(row["rx_window"]), int(row["rx2_sf"]))
        accepted = (float(row["accepted_pct"]),) * 3
        sent = tuple(float(row[f"{part}_pct"]) for part in ("transmitted", "low", "high"))
        table[key] = {"accepted": accepted, "transmitted": sent}
    return table


def setting(name: str, run: dict) -> tuple:
    if name in LIMITS:
        return (float(run["delay_ms"]),)
    if name == "e2":
        return (float(run["delay_ms"]), float(run["loss_pct"]))
    return (float(run["delay_ms"]), int(run["devices"]), int(run.get("rx_window", 0)), int(run.get("rx2_sf", 12)))


def quantities(name: str) -> dict[str, tuple[str, ...]]:
    if name in LIMITS:
        return {"RX1": ("RX1",), "RX2": ("RX2",), "in_time": ("RX1", "RX2")}
    if name == "e2":
        return {key: (key,) for key in CLASSES}
    return {"accepted": ("RX1", "RX2"), "transmitted": ("SENT",)}


def points(name: str, runs: list[dict], data: pathlib.Path) -> list[dict]:
    """One line for each setting and each quantity."""
    names = {1: ("delay_ms",), 2: ("delay_ms", "loss_pct"), 4: ("delay_ms", "devices", "rx_window", "rx2_sf")}
    groups = collections.defaultdict(list)
    for run in runs:
        groups[setting(name, run)].append(run | {"SENT": transmitted(run)})
    predicted = predictions(name, data)
    lines = []
    for key, group in sorted(groups.items()):
        total = sum(int(run["uplinks"]) for run in group)
        for quantity, classes in quantities(name).items():
            rates = [rate([run], classes) for run in group]
            count = sum(int(run[column]) for run in group for column in classes)
            low, high = wilson(count, total)
            expected, expected_low, expected_high = predicted[key][quantity]
            if quantity in ("in_time", "accepted"):  # no rule: RX1 and RX2, or the transmitted part, have it
                good = ""
            elif name in LIMITS:  # rule 3: each run in the interval between the runs of e0
                good = sum(expected_low <= value <= expected_high for value in rates)
            elif name == "e2":  # rule 4
                good = len(group) if low <= expected <= high else 0
            else:  # rule 5
                good = len(group) if expected_low <= statistics.mean(rates) <= expected_high else 0
            lines.append({
                **{column: f"{value:g}" for column, value in zip(names[len(key)], key, strict=True)},
                "quantity": quantity, "runs": len(group), "uplinks": total, "mean_pct": f"{statistics.mean(rates):.1f}",
                "sd_pct": f"{statistics.stdev(rates):.1f}" if len(rates) > 1 else "",
                "wilson_low_pct": f"{low:.1f}", "wilson_high_pct": f"{high:.1f}",
                "predicted_pct": f"{expected:.1f}", "predicted_low_pct": f"{expected_low:.1f}",
                "predicted_high_pct": f"{expected_high:.1f}", "runs_as_predicted": good,
            })  # fmt: skip
    return lines


def equation(row: dict, runs: list[dict], measured: float | None) -> dict:
    """The limit of the equation with the p of these runs, next to the measured limit. row: the prediction."""
    line = dict.fromkeys(("p_ms", "equation_ms", "equation_difference_ms", "equation_confirmed"), "")
    values = [float(run["p_50_ms"]) for run in runs if run.get("p_50_ms")]
    if measured is None or not values:
        return line
    p = statistics.median(values)
    expected = float(row["predicted_ms"]) + float(row["per_ms"]) * (p - float(row["p_ms"]))
    difference = measured - expected
    confirmed = int(abs(difference) <= TOLERANCE_MS[row["per_ms"]])
    return dict(zip(line, (f"{p:.1f}", f"{expected:.1f}", f"{difference:.1f}", confirmed), strict=True))


def limits(name: str, runs: list[dict], data: pathlib.Path) -> list[dict]:
    groups = collections.defaultdict(list)
    for run in runs:
        groups[float(run["delay_ms"])].append(run)
    lines = []
    for row in read_csv(data / "prediction-limits.csv"):
        if row["experiment"] != name:
            continue
        found = limit(groups, WINDOWS[row["window"]])
        low, high = float(row["low_ms"]), float(row["high_ms"])
        line = dict.fromkeys(("limit_ms", "limit_low_ms", "limit_high_ms", "difference_ms"), "")
        if found is not None:
            texts = [f"{value:.1f}" for value in (*found, found[0] - float(row["predicted_ms"]))]
            line = dict(zip(line, texts, strict=True))
        lines.append({
            "window": row["window"], **line, "predicted_ms": row["predicted_ms"], "predicted_low_ms": row["low_ms"],
            "predicted_high_ms": row["high_ms"], "as_predicted": int(found is not None and low <= found[0] <= high),
            **equation(row, runs, found[0] if found else None),
        })  # fmt: skip
    return lines


def predicted_limits(folder: pathlib.Path, p2: str | None, bridge_on_gateway: bool = False) -> list[dict]:
    """With the values of p of all the runs together, and of each run alone."""
    measured = Measured()
    for path in sorted(folder.glob("*.json")):
        measured.add(path)
    together = [p for run in measured.p for p in run]
    lines = []
    for name, (lead_time, rx1_delay, rx_window, p_shift) in (BRIDGE_LIMITS if bridge_on_gateway else LIMITS).items():
        times = Times(
            e=one_value("e", None, measured.e), p2=one_value("p2", p2, measured.p2), k=one_value("k", None, measured.k),
            lead_time=to_us(lead_time), rx1_delay=rx1_delay * 10**6, rx_window=rx_window, p_shift=p_shift * 1000,
            bridge_on_gateway=bridge_on_gateway,
        )  # fmt: skip
        alone = [half_delays_us(run, times) for run in measured.p]
        slower = half_delays_us([p + 1000 for p in together], times)
        for index, window in enumerate(WINDOWS):
            if rx_window == 2 and window == "RX1":
                continue
            values = [half_delays_us(together, times)[index], *sorted(run[index] for run in alone)]
            texts = [f"{value / 1000:.1f}" for value in (values[0], values[1], values[-1], median(together) + times.p_shift)]
            texts.append(f"{(slower[index] - values[0]) / 1000:.2f}")  # change of the limit for 1 ms of p
            names = ("experiment", "window", "predicted_ms", "low_ms", "high_ms", "p_ms", "per_ms")
            lines.append(dict(zip(names, (name, window, *texts), strict=True)))
    return lines


def write(lines: list[dict], handle) -> None:
    writer = csv.DictWriter(handle, list(lines[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare an experiment with its published prediction")
    parser.add_argument("name", nargs="?", choices=("e1", "e2", "e3", "e4", "e5", "e7", "e8", "e9", "e10"))
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"))
    parser.add_argument("--limits", type=pathlib.Path, metavar="FOLDER", help="write the predicted limits from the runs of FOLDER")
    parser.add_argument("--p2", metavar="MS", help="only with --limits")
    parser.add_argument("--bridge", choices=("gateway",), help="only with --limits: the bridge runs on the gateway")
    args = parser.parse_args()
    if (args.name is None) == (args.limits is None):
        parser.error("give NAME or --limits FOLDER")
    try:
        if args.limits:
            write(predicted_limits(args.limits, args.p2, args.bridge is not None), sys.stdout)
            return 0
        folder = args.data / args.name
        runs = read_csv(folder / "runs.csv")
        tables = {"points": points(args.name, runs, args.data)}
        if args.name in LIMITS:
            tables["limits"] = limits(args.name, runs, args.data)
        for table, lines in tables.items():
            with (folder / f"{table}.csv").open("w", newline="", encoding="ascii") as handle:
                write(lines, handle)
    except (OSError, ValueError, KeyError, IndexError) as exc:
        print(f"analyse.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    write(tables.get("limits", tables["points"]), sys.stdout)
    checked = [line for line in tables["points"] if line["runs_as_predicted"] != ""]
    good, total = sum(line["runs_as_predicted"] for line in checked), sum(line["runs"] for line in checked)
    print(f"{len(runs)} runs. As predicted: {good} of {total} rates", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
