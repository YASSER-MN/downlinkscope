#!/usr/bin/env python3
"""analyse.py - compare the measured runs of an experiment with the published prediction.

Usage: analyse.py NAME [--data data]
         reads data/NAME/runs.csv and data/prediction-*.csv, writes data/NAME/points.csv
         and, for an experiment about the delay, data/NAME/limits.csv
       analyse.py --limits FOLDER [--p2 MS] [--until DATE]
         the predicted limits, on the standard output (used by predict.sh). With --bridge gateway,
         those of e13, which were published later (data/prediction-limits-2.csv)
       analyse.py --limits FOLDER --server tts --e MS --k MS
         the three limits of e17, from the runs of e0-tts (data/prediction-limits-3.csv)

The rules are in docs/spec/SPEC.md: section 7, section 14 for e11 to e16, section 15 for e17, section 17 for e19, section 21 for
e22. They and this program were published before the first run of E1, and before the first run of E11. Each rate that
is not as predicted has one line on the error output. Exit code: 0 also if a prediction is wrong,
because this is a result. 2 an error.

On 26 December 2026 the server of the bench became faster: p is 315.4 ms, and it was 341.6 ms. So there is a second set of
predictions for e5, e7 and e9 to e15, in data/p-315/ (section 19). The third set, in data/p-311/, is for the second computer, where p is
310.8 ms (section 20). A campaign is compared with the set whose p is nearer to its own. e20 is e1 again with the faster server, and
e21 is e1 again on the second computer: each one is only in its set.

  Limit of a window: the delay where the rate of the runs together crosses 50 %. A rate
  can only decrease with the delay, so neighbours in the wrong order get their mean
  first. Then linear interpolation. The interval at 95 % comes from 2000 random draws of
  the runs of each delay. It does not know the step between two delays, so the table has also the
  two measured delays around the limit. The two intervals together are the honest one (data/README.md).

Two questions about each limit are separate:
  Is the prediction right?  The limit is in the interval that the runs of e0 give.
  Is the equation right?    The time p of the server moves by some ms from one night to
  another. So the equation is calculated again with the p of the campaign itself, and
  its result must be near the measured limit (TOLERANCE_MS).

e17 is with the second server. The first 5 uplinks of each run do not count, so the classes come from the
files runs/*.tool.csv, and not from runs.csv. The five runs of a delay are compared together. There are three limits:
the end of RX1, the start of RX2 and its end. RX2 starts and ends, so each of the two has its side of the
delay with the highest rate. e19 is the same server without the division by two. It has the same rules and no limits: its
delays are far from them.
"""

import argparse
import collections
import csv
import pathlib
import random
import statistics
import sys

from measures import FIRST_UPLINKS, median, read_csv, to_us
from model import SECOND, Times, half_delays_us, measured_runs, one_value, range_of, second_campaigns, second_limits_us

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
# E1 again near its limits: with the faster server, and on the second computer. Each one has its set of predictions.
AGAIN = {"e20": "p-315", "e21": "p-311"}
DELAY_EXPERIMENTS = LIMITS | BRIDGE_LIMITS | dict.fromkeys(AGAIN, LIMITS["e1"])
# A limit without delays near it in the list of the runs: e13 has 300 and 400 ms at the limit of RX1 (307 ms). A straight
# line between them gives 350 ms, which says nothing about the prediction. limits.csv has no line for it.
NOT_MEASURED = {("e13", "RX1")}
# The setting of the other experiments: the first columns of points.csv.
COLUMNS = {
    "e2": ("delay_ms", "loss_pct"), "e11": ("delay_ms", "second_delay_ms", "choice"), "e12": ("delay_up_ms", "delay_down_ms"),
    "e14": ("delay_ms", "jitter_ms"), "e15": ("delay_ms", "devices", "rx2_sf"), "e16": ("delay_ms",),
    "e17": ("delay_ms",), "e19": ("delay_ms",), "e22": ("delay_ms", "loss_pct"),
}  # fmt: skip
CHOICES = {("-1,8", ""): "slow", ("", ""): "random", ("", "100,1"): "priority"}  # signal and priority of a run of e11
WINDOWS = {"RX1": ("RX1",), "in_time": ("RX1", "RX2")}  # in_time: RX1 or RX2
LIMIT_COLUMNS = ("limit_ms", "limit_low_ms", "limit_high_ms", "above_ms", "below_ms")  # above, below: the measured delays around it
SECOND_WINDOWS = {"RX1_end": ("RX1",), "RX2_start": ("RX2",), "RX2_end": ("RX2",)}  # of e17
SECOND_EXPERIMENTS = ("e17", "e19")
POSSIBLE = "lost_rx2_possible"  # of these two: the uplink is lost, and an order for RX2 was possible at this moment
# For the equation. The key is the change of the limit for 1 ms of p. In 300 simulated campaigns
# with the runs of e0, 97 % of the differences or more were smaller.
TOLERANCE_MS = {"-0.50": 2.5, "-0.25": 1.5}
# The sets of predictions: the folder in data/, and the p of its runs in ms. The later ones are only for these experiments:
# e1 and e4 were measured before them, and p has no effect on the others at their delays.
SETS = {"": 341.6, "p-315": 315.4, "p-311": 310.8}
FASTER_EXPERIMENTS = ("e5", "e7", "e9", "e10", "e11", "e12", "e13", "e14", "e15")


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


def crossing(delays: list[float], rates: list[float], level: float = 50.0) -> tuple[float, float, float] | None:
    """The delay where the rate crosses the level, and the two measured delays around it. None if it does not cross it."""
    curve = decreasing(rates)
    for left, right, high, low in zip(delays, delays[1:], curve, curve[1:], strict=False):
        if high >= level > low:
            return left + (high - level) / (high - low) * (right - left), left, right
    return None


def rate(runs: list[dict], classes: tuple[str, ...]) -> float:
    return 100 * sum(int(run[name]) for run in runs for name in classes) / sum(int(run["uplinks"]) for run in runs)


def side(groups: dict[float, list[dict]], window: str) -> list[float]:
    """The delays for a limit, in the order where the rate can only decrease. For RX2 of e17: from the highest rate to
    the longer delays, or to the shorter ones."""
    delays = sorted(groups)
    if not window.startswith("RX2_"):
        return delays
    top = max(delays, key=lambda delay: rate(groups[delay], ("RX2",)))  # the first one if several
    return [delay for delay in delays if delay >= top] if window == "RX2_end" else [delay for delay in reversed(delays) if delay <= top]


def limit(groups: dict[float, list[dict]], classes: tuple[str, ...], window: str = "") -> tuple[float, ...] | None:
    """The numbers of LIMIT_COLUMNS in ms. The interval has only the variation between the runs (bootstrap). Between two measured
    delays, the limit comes from a straight line: so the reader also needs these two delays."""
    delays = side(groups, window)
    found = crossing(delays, [rate(groups[delay], classes) for delay in delays])
    if found is None:
        return None
    generator = random.Random(SEED)
    draws = []
    for _ in range(DRAWS):
        rates = [rate(generator.choices(groups[delay], k=len(groups[delay])), classes) for delay in delays]
        draw = crossing(delays, rates)
        if draw is not None:
            draws.append(draw[0])
    draws.sort()
    return found[0], draws[round(0.025 * (len(draws) - 1))], draws[round(0.975 * (len(draws) - 1))], *found[1:]


# --- Files ----------------------------------------------------------------


def transmitted(run: dict) -> int:
    """Uplinks with an accepted order that the radio transmitted."""
    return int(run["RX1"]) + int(run["RX2"]) - int(run["radio_busy"])


def columns(name: str) -> tuple[str, ...]:
    return ("delay_ms",) if name in DELAY_EXPERIMENTS else COLUMNS.get(name, ("delay_ms", "devices", "rx_window", "rx2_sf"))


def order_of_settings(key: tuple) -> list:
    """For sorted(): an empty value, for example no second gateway, comes first."""
    return [(value != "", value) for value in key]


def predictions(name: str, data: pathlib.Path) -> dict[tuple, dict[str, tuple[float, float, float]]]:
    """{setting: {quantity: (predicted, low, high)}}. low and high are equal if there is no interval."""
    if name in DELAY_EXPERIMENTS:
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
    if name == "e16":  # F21: no answer for a repeated frame
        near = {"first_RX1": 100, "first_LOST": 0, "repeated_NO_ORDER": 100}
        far = {"first_RX1": 0, "first_LOST": 100, "repeated_NO_ORDER": 100}
        return {(float(delay),): {key: (float(value),) * 3 for key, value in rates.items()} for delay, rates in ((100, near), (500, far))}
    if name in COLUMNS:  # e11, e12, e14, e15, e17, e19, e22
        table = {}
        for row in read_csv(data / f"prediction-{name}.csv"):
            key = tuple(row[column] if column == "choice" or row[column] == "" else float(row[column]) for column in columns(name))
            parts = {quantity: quantity.lower() for quantity in quantities(name)}
            if name in SECOND_EXPERIMENTS:  # this rate has no interval, and no rule
                row = row | {f"{POSSIBLE}{end}_pct": row[f"{POSSIBLE}_pct"] for end in ("_low", "_high")}
            table[key] = {quantity: tuple(float(row[f"{part}{end}_pct"]) for end in ("", "_low", "_high")) for quantity, part in parts.items()}
        return table
    table = {}
    for row in read_csv(data / "prediction-load.csv"):
        key = (float(row["delay_ms"]), int(row["devices"]), int(row["rx_window"]), int(row["rx2_sf"]))
        accepted = (float(row["accepted_pct"]),) * 3
        sent = tuple(float(row[f"{part}_pct"]) for part in ("transmitted", "low", "high"))
        table[key] = {"accepted": accepted, "transmitted": sent}
    return table


def published(name: str, runs: list[dict], data: pathlib.Path) -> pathlib.Path:
    """The folder of the predictions for these runs: the set whose p is nearer to their median p (sections 19 and 20). For each stored
    campaign, this is also the last set that was public for its computer before its first run: tests/bench/test_analyse.py checks it."""
    values = [float(run["p_50_ms"]) for run in runs if run.get("p_50_ms")]
    if name in AGAIN:
        return data / AGAIN[name]
    if name not in FASTER_EXPERIMENTS or not values:
        return data
    p = statistics.median(values) - LIMITS.get(name, (0, 0, 0, 0))[3]
    return data / min(SETS, key=lambda folder: abs(SETS[folder] - p))


def setting(name: str, run: dict) -> tuple:
    if name in DELAY_EXPERIMENTS or name in ("e16", *SECOND_EXPERIMENTS):
        return (float(run["delay_ms"]),)
    if name == "e11":
        if run["second_delay_ms"] == "":
            return (float(run["delay_ms"]), "", "alone")
        return (float(run["delay_ms"]), float(run["second_delay_ms"]), CHOICES[run["signal"], run["priority"]])
    if name == "e12":
        return (float(run["delay_ms"]), float(run["delay_down_ms"]))
    if name == "e14":
        return (float(run["delay_ms"]), float(run["jitter_ms"] or 0))
    if name == "e15":
        return (float(run["delay_ms"]), float(run["devices"]), float(run["rx2_sf"]))
    if name in ("e2", "e22"):
        return (float(run["delay_ms"]), float(run["loss_pct"]))
    return (float(run["delay_ms"]), int(run["devices"]), int(run.get("rx_window", 0)), int(run.get("rx2_sf", 12)))


def quantities(name: str) -> dict[str, tuple[str, ...]]:
    """The columns of a run that belong to each quantity."""
    if name in ("e11", "e12", "e14"):
        return {key: (key,) for key in ("RX1", "RX2", "LOST")}
    if name == "e22":  # an order that comes after the end of the run is not in the capture, and it is lost too
        return {"RX1": ("RX1",), "RX2": ("RX2",), "LOST": ("LOST", "NO_ORDER")}
    if name == "e15":
        return {"not_received": ("not_received",), "accepted": ("RX1", "RX2"), "transmitted": ("SENT",)}
    if name == "e16":
        return {key: (key,) for key in ("first_RX1", "first_LOST", "repeated_NO_ORDER")}
    if name in SECOND_EXPERIMENTS:
        return {key: (key,) for key in (*CLASSES, POSSIBLE)}
    if name in DELAY_EXPERIMENTS:
        return {"RX1": ("RX1",), "RX2": ("RX2",), "in_time": ("RX1", "RX2")}
    if name == "e2":
        return {key: (key,) for key in CLASSES}
    return {"accepted": ("RX1", "RX2"), "transmitted": ("SENT",)}


def frames(tool: list[dict], uplinks: int) -> dict[str, int]:
    """For e16: the results of the first frames, and of the same frames when the device sends them again."""
    counts = dict.fromkeys(quantities("e16"), 0)
    seen: collections.Counter = collections.Counter()
    for row in tool:
        frame = (row["dev_addr"], row["f_cnt"])
        name = f"{'repeated' if seen[frame] else 'first'}_{row['class']}"
        seen[frame] += 1
        if name in counts:
            counts[name] += 1
    if len(seen) != uplinks or set(seen.values()) != {2}:
        raise ValueError(f"{len(seen)} frames, {len(tool)} uplinks, and not {uplinks} frames two times")
    return counts


def without_first(run: dict, folder: pathlib.Path) -> dict:
    """A run of e17 or e19 without its first uplinks: this server does not know the round trip yet. The margin of an order is
    the time that is left for the gateway, and the window RX2 is 1 s later."""
    tool = read_csv(folder / f"{run['run']}.tool.csv")
    if len(tool) != int(run["uplinks"]):
        raise ValueError(f"{run['run']}: {len(tool)} uplinks in the file of the tool, and {run['uplinks']} in runs.csv")
    tool = tool[FIRST_UPLINKS:]
    counts = {name: sum(row["class"] == name for row in tool) for name in CLASSES}
    margins = [to_us(row["rx1_margin_ms"]) for row in tool if row["class"] == "LOST" and row["rx1_margin_ms"]]
    return run | counts | {POSSIBLE: sum(margin + 10**6 > 0 for margin in margins), "uplinks": len(tool)}


def is_together(name: str, key: tuple) -> bool:
    """The experiments with a result that is a matter of chance: the runs of a setting are compared together."""
    return name in ("e14", "e15", "e22", *SECOND_EXPERIMENTS) or (name == "e11" and key[2] in ("random", "priority"))


def points(name: str, runs: list[dict], data: pathlib.Path) -> list[dict]:
    """One line for each setting and each quantity."""
    groups = collections.defaultdict(list)
    for run in runs:
        more = {"SENT": transmitted(run)}
        if name == "e16":
            more |= frames(read_csv(data / name / "runs" / f"{run['run']}.tool.csv"), int(run["uplinks"]))
        groups[setting(name, run)].append(run | more)
    predicted = predictions(name, published(name, runs, data))
    lines = []
    for key in sorted(groups, key=order_of_settings):
        group = groups[key]
        total = sum(int(run["uplinks"]) for run in group)
        for quantity, classes in quantities(name).items():
            rates = [rate([run], classes) for run in group]
            count = sum(int(run[column]) for run in group for column in classes)
            low, high = wilson(count, total)
            expected, expected_low, expected_high = predicted[key][quantity] if key in predicted else (None,) * 3
            if expected is None:
                good = ""  # a delay that this set does not have: p changed after the list was made
            elif quantity in ("in_time", POSSIBLE) or (quantity == "accepted" and name != "e15"):
                good = ""  # no rule: RX1 and RX2, or the transmitted part, have it
            elif is_together(name, key):  # sections 14, 15, 17 and 21. The last digit of the mean can be too low
                good = len(group) if expected_low - 1e-9 <= statistics.mean(rates) <= expected_high + 1e-9 else 0
            elif name in DELAY_EXPERIMENTS or name in ("e11", "e12", "e16"):  # rule 3: each run in the interval between the runs of e0
                good = sum(expected_low <= value <= expected_high for value in rates)
            elif name == "e2":  # rule 4
                good = len(group) if low <= expected <= high else 0
            else:  # rule 5
                good = len(group) if expected_low <= statistics.mean(rates) <= expected_high else 0
            lines.append({
                **{column: value if isinstance(value, str) else f"{value:g}" for column, value in zip(columns(name), key, strict=True)},
                "quantity": quantity, "runs": len(group), "uplinks": total, "mean_pct": f"{statistics.mean(rates):.1f}",
                "sd_pct": f"{statistics.stdev(rates):.1f}" if len(rates) > 1 else "",
                "wilson_low_pct": f"{low:.1f}", "wilson_high_pct": f"{high:.1f}",
                **{f"predicted{end}_pct": "" if value is None else f"{value:.1f}"
                   for end, value in (("", expected), ("_low", expected_low), ("_high", expected_high))},
                "runs_as_predicted": good,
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
    confirmed = int(abs(difference) <= TOLERANCE_MS[row["per_ms"]]) if row["experiment"] != "e17" else ""  # no rule for e17
    return dict(zip(line, (f"{p:.1f}", f"{expected:.1f}", f"{difference:.1f}", confirmed), strict=True))


def limits(name: str, runs: list[dict], data: pathlib.Path) -> list[dict]:
    groups = collections.defaultdict(list)
    for run in runs:
        groups[float(run["delay_ms"])].append(run)
    lines = []
    file = "prediction-limits-3.csv" if name == "e17" else "prediction-limits-2.csv" if name in BRIDGE_LIMITS else "prediction-limits.csv"
    for row in read_csv(published(name, runs, data) / file):
        if row["experiment"] != name or (name, row["window"]) in NOT_MEASURED:
            continue
        found = limit(groups, (WINDOWS | SECOND_WINDOWS)[row["window"]], row["window"])
        low, high = float(row["low_ms"]), float(row["high_ms"])
        line = dict.fromkeys((*LIMIT_COLUMNS, "difference_ms"), "")
        if found is not None:
            texts = [f"{value:.1f}" for value in (*found, found[0] - float(row["predicted_ms"]))]
            line = dict(zip(line, texts, strict=True))
        lines.append({
            "window": row["window"], **line, "predicted_ms": row["predicted_ms"], "predicted_low_ms": row["low_ms"],
            "predicted_high_ms": row["high_ms"], "as_predicted": int(found is not None and low <= found[0] <= high),
            **equation(row, runs, found[0] if found else None),
        })  # fmt: skip
    return lines


def predicted_limits(folder: pathlib.Path, p2: str | None, bridge_on_gateway: bool = False, until: str = "") -> list[dict]:
    """With the values of p of all the runs together, and of each run alone. The interval is never smaller than the tolerance
    of the equation: if p is very stable, it would be smaller than the step between two delays."""
    measured = measured_runs([folder], until)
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
            value = half_delays_us(together, times)[index]
            change = f"{(slower[index] - value) / 1000:.2f}"  # of the limit, for 1 ms of p
            tolerance = to_us(str(TOLERANCE_MS[change]))
            low, high = min(value - tolerance, *(run[index] for run in alone)), max(value + tolerance, *(run[index] for run in alone))
            texts = [*(f"{number / 1000:.1f}" for number in (value, low, high, median(together) + times.p_shift)), change]
            names = ("experiment", "window", "predicted_ms", "low_ms", "high_ms", "p_ms", "per_ms")
            lines.append(dict(zip(names, (name, window, *texts), strict=True)))
    return lines


def predicted_limits_of_second(folder: pathlib.Path, e: str | None, k: str | None) -> list[dict]:
    """The three limits of e17, with all the values of p together. The interval is the one of a campaign, as for the rates."""
    measured = measured_runs([folder], server=SECOND)
    times = Times(e=one_value("e", e, measured.e), p2=0, k=one_value("k", k, measured.k), lead_time=to_us("42.5"), rx1_delay=10**6)
    together = sorted(p for run in measured.p for p in run)
    values, slower = second_limits_us(together, times), second_limits_us([p + 1000 for p in together], times)
    campaigns = [second_limits_us(campaign, times) for campaign in second_campaigns(measured.p)]
    lines = []
    for index, window in enumerate(SECOND_WINDOWS):
        numbers = (values[index], *range_of([campaign[index] for campaign in campaigns]), median(together))
        texts = [*(f"{value / 1000:.1f}" for value in numbers), f"{(slower[index] - values[index]) / 1000:.2f}"]
        names = ("experiment", "window", "predicted_ms", "low_ms", "high_ms", "p_ms", "per_ms")
        lines.append(dict(zip(names, ("e17", window, *texts), strict=True)))
    return lines


def write(lines: list[dict], handle) -> None:
    writer = csv.DictWriter(handle, list(lines[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare an experiment with its published prediction")
    parser.add_argument("name", nargs="?", choices=[f"e{number}" for number in range(1, 23) if number not in (6, 18)])
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"))
    parser.add_argument("--limits", type=pathlib.Path, metavar="FOLDER", help="write the predicted limits from the runs of FOLDER")
    parser.add_argument("--p2", metavar="MS", help="only with --limits")
    parser.add_argument("--until", default="", metavar="DATE", help="only with --limits: the runs that started before this moment")
    parser.add_argument("--bridge", choices=("gateway",), help="only with --limits: the bridge runs on the gateway")
    parser.add_argument("--server", choices=(SECOND,), help="only with --limits: the three limits of e17")
    for value in ("e", "k"):
        parser.add_argument(f"--{value}", metavar="MS", help="only with --server")
    args = parser.parse_args()
    if (args.name is None) == (args.limits is None):
        parser.error("give NAME or --limits FOLDER")
    if args.server and (args.name or args.p2 or args.bridge or args.until) or (args.e or args.k) and not args.server:
        parser.error("--server only with --limits, --e and --k")
    if args.until and not args.limits:
        parser.error("--until only with --limits")
    try:
        if args.server:
            write(predicted_limits_of_second(args.limits, args.e, args.k), sys.stdout)
            return 0
        if args.limits:
            write(predicted_limits(args.limits, args.p2, args.bridge is not None, args.until), sys.stdout)
            return 0
        folder = args.data / args.name
        runs = read_csv(folder / "runs.csv")
        if args.name in SECOND_EXPERIMENTS:
            runs = [without_first(run, folder / "runs") for run in runs]
        tables = {"points": points(args.name, runs, args.data)}
        if args.name in DELAY_EXPERIMENTS or args.name == "e17":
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
    for line in checked:
        if line["runs_as_predicted"] < line["runs"]:
            where = ", ".join(f"{column} {line[column] or '-'}" for column in columns(args.name))
            print(f"not as predicted: {where}, {line['quantity']}: {line['mean_pct']} %, predicted {line['predicted_pct']} % "
                  f"({line['predicted_low_pct']} to {line['predicted_high_pct']}), {line['runs_as_predicted']} of {line['runs']} runs",
                  file=sys.stderr)  # fmt: skip
    print(f"{len(runs)} runs. As predicted: {good} of {total} rates", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
