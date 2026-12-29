#!/usr/bin/env python3
"""secondary.py - the two limits from the measured time of each uplink. A second analysis, written while E1 was running.

Usage: secondary.py FOLDER [--rx1 290:320] [--rx2 392:412] [--k 0.70]
  FOLDER has runs.csv and runs/NAME.tool.csv, as data/e0. The first two options are the delays near each limit, in ms:
  the steps of 2 ms of E1. --k is the time of the gateway before its decision, in ms. Output: one line for each window
  (CSV), and the same result as a text on the standard error output.
       secondary.py --experiment NAME [--data data]
  The same analysis for an experiment of this repository, after analyse.py: writes data/NAME/secondary.csv. The runs are
  those at most 21 ms from the limit in limits.csv, and k is the one of the state of the server (SPEC.md, sections 7, 19).
Exit code: 0 also if the equation is not confirmed, because this is a result. 2 an error.

The published method (analyse.py) counts how many uplinks are in time at each delay. This method uses the same uplinks,
but it asks for each one: how much time was left when its order arrived?

  left   time from the arrival of the order to the start of its window: R - arrival for RX1, R + 1 s - arrival for RX2
  need   the time that the gateway really needs. The equation says m + k. It is measured here with the
         answers of the gateway: as many orders had less time than `need` as the gateway refused for a late arrival
  limit  if the delay grows by 1 ms, an order has 2 ms less for RX1, and 4 ms less for RX2 after a refused RX1. It is 2 ms
         for RX2 too if the server sends this order alone (e7), or if the bridge is on the gateway (e13).
         So the own limit of an uplink is: delay + (left - need) / 2, or / 4. The limit of a repetition is the median
         of the own limits of its uplinks: at this delay, half of them are in time. The result is the mean of the
         repetitions

Rules, fixed now:
  1. Only the runs near the limit count, and only confirmed uplinks that are complete (the same uplinks as in the rates).
     An uplink without the order is never in time. An uplink that got RX1 has no order for RX2, and it is in time.
  2. The interval at 95 % is mean +- t * sd / sqrt(n) of the limits of the n repetitions, with t of Student for n - 1.
     A repetition is the unit, not a run: neighbouring runs have similar values of p (statistics.md, question 1).
  3. The equation is confirmed for a window if `need` differs by 0.5 ms or less from m + k. With large steps of the delay and a
     regular server, no order has a time near `need`: the answers then say only between which two times it is. If m + k is
     between them, the answers agree with the equation, but they cannot confirm it, and need_confirmed is empty.

Only the standard library is necessary.
"""

import argparse
import collections
import csv
import math
import pathlib
import statistics
import sys

from analyse import DELAY_EXPERIMENTS, SETS, published

# Time of the gateway before its decision, for each set of predictions of analyse.py: SPEC.md, section 7 (e0) and section 19.
K_MS = {"": 0.70, "p-315": 0.14, "p-311": 0.20}
NEAR_MS = 21  # a run counts if its delay is not farther from the limit
TOLERANCE_MS = 0.5
STUDENT = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262}
LATE = ("TOO_LATE", "TOO_EARLY")  # both can mean a late order (SPEC.md, section 2)
WINDOWS = {"RX1": ("rx1", 0), "in_time": ("rx2", 1)}  # columns of the tool, start of the window after R in s
SLOPES = {"RX1": 2, "in_time": 4}  # ms that an order loses for each ms of delay


def read_csv(path: pathlib.Path) -> list[dict]:
    with path.open(newline="", encoding="ascii") as handle:
        return list(csv.DictReader(handle))


def median(values: list[float]) -> float:
    """The value at the rank ceil(n / 2), as in the tool and in measures.py."""
    return sorted(values)[(len(values) + 1) // 2 - 1]


def accepted(answer: str) -> bool:
    return answer == "NONE" or answer.startswith("warn:")


def uplinks(tool: list[dict], window: str, delay: float, slope: float) -> list[tuple[float, float, str]]:
    """(left, left at the delay 0, answer of the gateway) for each uplink of a run. Without an order: -inf, or inf for RX1."""
    column, start = WINDOWS[window]
    lines = []
    for row in tool:
        if row["confirmed"] != "1" or row["complete"] != "1":
            continue
        if window == "in_time" and row["class"] == "RX1":
            lines.append((math.inf, math.inf, ""))
        elif not row[f"{column}_arrival_ms"]:
            lines.append((-math.inf, -math.inf, ""))
        else:
            left = 1000 * (int(row["rx1_delay_s"]) + start) - float(row[f"{column}_arrival_ms"])
            lines.append((left, left + slope * delay, row[f"{column}_answer"]))
    return lines


def needed(lines: list[tuple[float, float, str]]) -> tuple[float, float, float]:
    """The time that the gateway needs, the lowest time of an accepted order, and the highest time of a late order."""
    yes = [left for left, _, answer in lines if accepted(answer)]
    late = [left for left, _, answer in lines if answer in LATE]
    if not yes or not late:
        raise ValueError(f"{len(yes)} accepted and {len(late)} late orders: the limit is not between these delays")
    ordered = sorted(yes + late)
    return (ordered[len(late) - 1] + ordered[len(late)]) / 2, min(yes), max(late)


def analyse(folder: pathlib.Path, window: str, low: float, high: float, k: float, slope: float) -> dict[str, str]:
    """One line of the output."""
    runs = [run for run in read_csv(folder / "runs.csv") if low <= float(run["delay_ms"]) <= high]
    if not runs:
        raise ValueError(f"{folder}: no run between {low:g} and {high:g} ms")
    groups, lead_times = collections.defaultdict(list), set()
    for run in runs:
        tool = read_csv(folder / "runs" / f"{run['run']}.tool.csv")
        groups[int(run["repetition"])] += uplinks(tool, window, float(run["delay_ms"]), slope)
        lead_times |= {float(row["m_ms"]) for row in tool}
    if len(lead_times) != 1:
        raise ValueError(f"{folder}: the runs have different values of m: {sorted(lead_times)}")
    if len(groups) not in STUDENT:
        raise ValueError(f"{folder}: {len(groups)} repetitions. The method needs 2 to 10")
    lines = [line for group in groups.values() for line in group]
    need, first_accepted, last_late = needed(lines)
    limits = [(median([zero for _, zero, _ in groups[number]]) - need) / slope for number in sorted(groups)]
    if not all(map(math.isfinite, limits)):
        raise ValueError(f"{folder}: a repetition where half of the uplinks have no order")
    middle = statistics.mean(limits)
    half = STUDENT[len(limits)] * statistics.stdev(limits) / math.sqrt(len(limits))
    expected = lead_times.pop() + k
    unknown = last_late < expected < first_accepted and first_accepted - last_late > 2 * TOLERANCE_MS  # rule 3
    confirmed = "" if unknown else "1" if abs(need - expected) <= TOLERANCE_MS else "0"
    others = sum(1 for _, _, answer in lines if answer and not accepted(answer) and answer not in LATE)
    return {
        "window": window, "runs": str(len(runs)), "uplinks": str(len(lines)),
        "without_order": str(sum(1 for left, _, _ in lines if left == -math.inf)), "other_answers": str(others),
        "need_ms": f"{need:.2f}", "need_expected_ms": f"{expected:.2f}", "need_confirmed": confirmed,
        "accepted_from_ms": f"{first_accepted:.2f}", "late_up_to_ms": f"{last_late:.2f}",
        "limit_ms": f"{middle:.2f}", "limit_low_ms": f"{middle - half:.2f}", "limit_high_ms": f"{middle + half:.2f}",
        "repetitions_ms": " ".join(f"{value:.2f}" for value in limits),
    }  # fmt: skip


def experiment(name: str, data: pathlib.Path) -> list[dict[str, str]]:
    """The windows, the delays, the slopes and k of an experiment, from its limits and from the published prediction."""
    runs = read_csv(data / name / "runs.csv")
    p = statistics.median(float(run["p_50_ms"]) for run in runs) - DELAY_EXPERIMENTS[name][3]
    k = K_MS[min(SETS, key=lambda state: abs(SETS[state] - p))]
    folder = published(name, runs, data)
    rows = [row for file in ("prediction-limits.csv", "prediction-limits-2.csv") for row in read_csv(folder / file)]
    slopes = {row["window"]: -1 / float(row["per_ms"]) for row in rows if row["experiment"] == name}
    limits = {row["window"]: float(row["limit_ms"]) for row in read_csv(data / name / "limits.csv")}
    if limits.get("RX1") == limits["in_time"]:
        del limits["in_time"]  # e4: RX2 ends at a shorter delay than RX1, so no uplink needs it
    return [analyse(data / name, window, limit - NEAR_MS, limit + NEAR_MS, k, slopes[window]) for window, limit in limits.items()]


def explain(line: dict[str, str]) -> str:
    name = {"RX1": "RX1", "in_time": "RX1 or RX2"}[line["window"]]
    verdict = {"1": "confirmed", "0": "NOT confirmed", "": "possible, but no order had a time near it"}[line["need_confirmed"]]
    return (
        f"{name}: {line['uplinks']} uplinks of {line['runs']} runs, {line['without_order']} without the order, {line['other_answers']} with another answer.\n"
        f"  The gateway needs {line['need_ms']} ms. Equation: {line['need_expected_ms']} ms, {verdict} (tolerance {TOLERANCE_MS} ms).\n"
        f"  It accepted orders with {line['accepted_from_ms']} ms or more, and refused orders with up to {line['late_up_to_ms']} ms.\n"
        f"  Limit {line['limit_ms']} ms, interval at 95 % {line['limit_low_ms']} to {line['limit_high_ms']} ms. Each repetition: {line['repetitions_ms']} ms"
    )


def delays(text: str) -> tuple[float, float]:
    low, high = (float(part) for part in text.split(":"))
    if low > high:
        raise ValueError(text)
    return low, high


def write(lines: list[dict[str, str]], handle) -> None:
    writer = csv.DictWriter(handle, list(lines[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="The two limits from the measured time of each uplink")
    parser.add_argument("folder", type=pathlib.Path, nargs="?")
    parser.add_argument("--rx1", type=delays, default=(290.0, 320.0), metavar="LOW:HIGH", help="delays near the limit of RX1 (default: 290:320)")
    parser.add_argument("--rx2", type=delays, default=(392.0, 412.0), metavar="LOW:HIGH", help="delays near the limit of RX2 (default: 392:412)")
    parser.add_argument("--k", type=float, default=K_MS[""], metavar="MS", help="time of the gateway before its decision (default: 0.70)")
    parser.add_argument("--experiment", choices=DELAY_EXPERIMENTS, help="write data/NAME/secondary.csv")
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"))
    args = parser.parse_args()
    if (args.folder is None) == (args.experiment is None):
        parser.error("give FOLDER or --experiment NAME")
    try:
        if args.experiment:
            lines = experiment(args.experiment, args.data)
            with (args.data / args.experiment / "secondary.csv").open("w", newline="", encoding="ascii") as handle:
                write(lines, handle)
        else:
            ranges = {"RX1": args.rx1, "in_time": args.rx2}
            lines = [analyse(args.folder, window, *ranges[window], args.k, SLOPES[window]) for window in WINDOWS]
            write(lines, sys.stdout)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"secondary.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print("\n".join(map(explain, lines)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
