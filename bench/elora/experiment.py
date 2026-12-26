#!/usr/bin/env python3
"""experiment.py - experiment E18: the emulator ELoRa and The Things Stack, with a delay between them.

ELoRa is not modified. Its example for The Things Stack has a constant delay of 2 ms between the
gateways and the server. Here link.py adds the delay of the experiment in each direction.

Usage: bench/elora/experiment.py NAME [--server ADDRESS]
         NAME: e18 (0, 250, 350 and 600 ms, three runs of 5 minutes for each one, about 65 minutes) or
         pilot4 (one run of 2 minutes for each delay: a trial, not a result)
       bench/elora/experiment.py --table data/e18
         the table points.csv again, from runs/*.tool.csv
Results: results/NAME/ for each run, then data/e18/ (not for the pilot): runs.csv, points.csv and the
tables of the tool. A run with a problem is measured again, three times at the most.
"""

import argparse
import csv
import datetime
import json
import pathlib
import random
import re
import shutil
import signal
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
from campaign import waits_for_publication  # noqa: E402
from link import stop  # noqa: E402
from measures import five_numbers, read_csv, to_us  # noqa: E402

LINK = pathlib.Path(__file__).with_name("link.py")
FIRST_NUMBERS = {"e18": 1, "pilot4": 101}  # of the gateways and of the random numbers. The largest one is 126
PLANS = {"e18": ((0, 250, 350, 600), 3, 5), "pilot4": ((0, 250, 350, 600), 1, 2)}  # delays in ms, repetitions, minutes
CLASSES = ("RX1", "RX2", "LOST", "NO_ORDER")
MAX_TRIES = 3
MAX_EXTRA_ROUND_TRIP_US = 5000
MIN_UPLINKS_PER_MINUTE = 6  # 60 devices send about 15
MAX_CLOCK_STEP_US = 4000
LAST_LINE = re.compile(r"downlinkscope: \d+ datagrams, 0 malformed; \d+ packets, 0 malformed; 0 dropped by the kernel")
ROUND_TRIP = re.compile(r"^  Round trip in ms +([\d.]+) +([\d.]+) +([\d.]+) +([\d.]+) +([\d.]+)$", re.MULTILINE)
SERVER_TIME = re.compile(r"^  Server in ms +([\d.]+) +([\d.]+) +([\d.]+) +([\d.]+) +([\d.]+)$", re.MULTILINE)


def plan(name: str) -> list[dict]:
    """A random order in each repetition, always the same one, as in bench/plan.py."""
    delays, repetitions, minutes = PLANS[name]
    runs = []
    for repetition in range(1, repetitions + 1):
        order = list(delays)
        random.Random(f"{name} {repetition}").shuffle(order)
        runs += [{"run": f"d{delay:03}-r{repetition}", "delay_ms": delay, "repetition": repetition, "minutes": minutes} for delay in order]
    return runs


def rx2_was_possible(row: dict) -> bool:
    """The uplink is lost, and at the arrival of its order for RX1 there was enough time for RX2, 1 s later."""
    return row["class"] == "LOST" and row["rx2_arrival_ms"] == "" and to_us(row["rx1_margin_ms"]) + 1_000_000 > 0


def is_accepted(answer: str) -> bool:
    return answer == "NONE" or answer.startswith("warn:")


def signed_32(ticks: int) -> int:
    """The difference of two values of the counter tmst, from -2^31 to 2^31 - 1."""
    return (ticks + 2**31) % 2**32 - 2**31


def add_waits(table: list[dict]) -> list[dict]:
    """The time that each uplink waits in the gateway, in us. tmst is the end of its reception, and time_s is the
    capture of its packet. The difference is never smaller than in the best case, so its smallest value of the run is
    the zero. The emulator and the capture use the same clock. With a real gateway the two clocks drift. tmst has 32
    bits and returns to 0, so all the times count from the first uplink, less than 35 minutes away."""
    if not table:
        return []
    start_us, start_tmst = to_us(table[0]["time_s"] + "e3"), int(table[0]["tmst"])
    differences = [to_us(row["time_s"] + "e3") - start_us - signed_32(int(row["tmst"]) - start_tmst) for row in table]
    return [row | {"wait_us": difference - min(differences)} for row, difference in zip(table, differences, strict=True)]


def clock_step_us(table: list[dict]) -> int:
    """The smallest wait of the first half of the run and that of the second half are both near 0. Else one of the two
    clocks moved, and this looks like a wait."""
    waits = [row["wait_us"] for row in add_waits(table)]
    half = len(waits) // 2
    return abs(min(waits[:half]) - min(waits[half:]))


def orders_of(closed: list[dict]) -> list[tuple[int, bool, int]]:
    """Of each order that has an answer: its margin in us, if the gateway accepted it, and the wait of its uplink."""
    return [(to_us(row[f"{window}_margin_ms"]), is_accepted(row[f"{window}_answer"]), row["wait_us"])
            for row in closed for window in ("rx1", "rx2") if row[f"{window}_answer"] not in ("", "NO_TX_ACK")]  # fmt: skip


def closed_uplinks(table: list[dict]) -> list[dict]:
    """The uplinks of one run that are not open at its end, with their wait."""
    return [row for row in add_waits(table) if row["complete"] == "1"]


def count(closed: list[dict]) -> dict[str, int]:
    """The counts of one run, or of several runs together."""
    orders = orders_of(closed)
    return {
        "uplinks": len(closed),
        **{name: sum(row["class"] == name for row in closed) for name in CLASSES},
        "lost_rx2_possible": sum(rx2_was_possible(row) for row in closed),
        "orders": len(orders),
        "sign_right": sum((margin > 0) == accepted for margin, accepted, _ in orders),
    }


def times(closed: list[dict]) -> dict[str, str]:
    """The waits, and the edge of the acceptance on the scale "margin minus wait". If the tool is right, each accepted
    order is above each refused one, and the edge is the time that the capture cannot show: 2 ms of the example of
    ELoRa in each direction."""
    waits = five_numbers([row["wait_us"] for row in closed])
    refused = [margin - wait for margin, accepted, wait in orders_of(closed) if not accepted]
    accepted = [margin - wait for margin, accepted, wait in orders_of(closed) if accepted]
    values = {
        "wait_50_ms": waits[2], "wait_95_ms": waits[3], "wait_max_ms": waits[4],
        "largest_refused_margin_ms": max((margin for margin, good, _ in orders_of(closed) if not good), default=None),
        "largest_refused_ms": max(refused, default=None), "smallest_accepted_ms": min(accepted, default=None),
    }  # fmt: skip
    return {name: "" if value is None else f"{value / 1000:.3f}" for name, value in values.items()}


def problems(run: dict, state: int, table: list[dict], summary: str, last: str) -> list[str]:
    """Reasons why a run is not good."""
    found = []
    if state != 0:
        found.append(f"exit code {state}")
    if not LAST_LINE.search(last):
        found.append(f"last line of the tool: {last.strip()}")
    match = ROUND_TRIP.search(summary)
    extra = to_us(match[3]) - 2000 * run["delay_ms"] if match else -1
    if not 0 <= extra <= MAX_EXTRA_ROUND_TRIP_US:
        found.append(f"round trip: {extra} us more than two delays" if match else "no round trip")
    if len(table) < MIN_UPLINKS_PER_MINUTE * run["minutes"]:
        found.append(f"only {len(table)} uplinks")
    elif (step := clock_step_us(table)) > MAX_CLOCK_STEP_US:
        found.append(f"the clocks moved by {step} us")
    return found


def points(folder: pathlib.Path) -> list[dict]:
    """One line for each delay: its runs together."""
    lines = []
    for delay in PLANS["e18"][0]:
        files = sorted((folder / "runs").glob(f"d{delay:03}-r*.tool.csv"))
        closed = [row for path in files for row in closed_uplinks(read_csv(path))]
        total = count(closed)
        rates = {f"{name}_pct": f"{100 * total[name] / total['uplinks']:.1f}" for name in (*CLASSES, "lost_rx2_possible")}
        lines.append({"delay_ms": delay, "runs": len(files), "uplinks": total["uplinks"], **rates, "orders": total["orders"], "sign_right": total["sign_right"], **times(closed)})
    return lines


def write_csv(path: pathlib.Path, lines: list[dict]) -> None:
    with path.open("w", newline="", encoding="ascii") as handle:
        writer = csv.DictWriter(handle, lines[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(lines)


def measure(run: dict, folder: pathlib.Path, number: int, server: list[str]) -> tuple[dict, list[str]]:
    command = [sys.executable, LINK, "--delay-ms", str(run["delay_ms"]), "--minutes", str(run["minutes"]), "--number", str(number), *server, folder]
    process = subprocess.Popen(command)
    try:
        state = process.wait()
    except BaseException:  # not subprocess.run: it kills link.py, and then the emulator and the capture stay
        process.terminate()
        process.wait(40)
        raise
    try:
        table = read_csv(folder / "table.csv")
        summary, last = ((folder / name).read_text() for name in ("summary.txt", "last.txt"))
    except (OSError, ValueError) as exc:
        return {}, [f"exit code {state}, {exc}"]
    found = problems(run, state, table, summary, last)
    if found:
        return {}, found
    medians = {name: pattern.search(summary)[3] for name, pattern in (("round_trip_50_ms", ROUND_TRIP), ("p_50_ms", SERVER_TIME))}
    begin = json.loads((folder / "run.json").read_text())["begin"]
    date = datetime.datetime.fromtimestamp(begin, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return run | {"number": number, "date": date, **count(closed_uplinks(table)), **medians}, []


def git(*arguments: str) -> str:
    return subprocess.run(["git", "-C", ROOT, *arguments], check=True, capture_output=True, text=True).stdout.strip()


def campaign(name: str, server: list[str]) -> int:
    data = ROOT / "data" / name
    if waits_for_publication(name, ROOT / "docs/spec/SPEC.md"):
        raise SystemExit("experiment.py: error: the prediction of e18 is not published: section 16 of docs/spec/SPEC.md has no date")
    if name == "e18" and data.exists():
        raise SystemExit(f"experiment.py: error: {data} exists. A result is never replaced")
    if name == "e18" and git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("experiment.py: error: the code has changes that are not committed")
    commit = git("rev-parse", "--short", "HEAD")
    results = ROOT / "results" / name / datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    lines, number = [], FIRST_NUMBERS[name] - 1
    for run in plan(name):
        for tries in range(1, MAX_TRIES + 1):
            number += 1  # a new gateway for each attempt
            folder = results / f"{run['run']}-{number:03}"
            line, found = measure(run, folder, number, server)
            if not found:
                break
            print(f"{run['run']}: refused, measured again: {'; '.join(found)}", file=sys.stderr, flush=True)
        else:
            print(f"experiment.py: error: {run['run']} failed {MAX_TRIES} times. The good runs are in {results}", file=sys.stderr)
            return 1
        lines.append(line | {"tries": tries, "commit": commit, "folder": folder.name})
        shares = ", ".join(f"{key} {100 * line[key] / line['uplinks']:.0f} %" for key in CLASSES)
        print(f"{run['run']}: {line['uplinks']} uplinks: {shares}; sign of the margin right for {line['sign_right']} of {line['orders']} orders", flush=True)
    write_csv(results / "runs.csv", lines)
    if name == "e18":
        (data / "runs").mkdir(parents=True)
        for line in lines:
            shutil.copy(results / line["folder"] / "table.csv", data / "runs" / f"{line['run']}.tool.csv")
        write_csv(data / "runs.csv", lines)
        write_csv(data / "points.csv", points(data))
    print(f"results: {results.relative_to(ROOT)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", nargs="?", choices=PLANS)
    parser.add_argument("--table", type=pathlib.Path)
    parser.add_argument("--server")
    args = parser.parse_args()
    if (args.name is None) == (args.table is None):
        parser.error("give a name or --table")
    if args.table:
        write_csv(args.table / "points.csv", points(args.table))
        return 0
    signal.signal(signal.SIGTERM, stop)
    return campaign(args.name, ["--server", args.server] if args.server else [])


if __name__ == "__main__":
    sys.exit(main())
