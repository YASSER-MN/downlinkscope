#!/usr/bin/env python3
"""validate.py - compare the tool with two independent sources, for each run of a folder.

Usage: validate.py results/<time>-validate [--tool build/downlinkscope]

  A  packets: the log of the gateway has the same datagrams (type, token), in the
     same order, as the tool sees in the capture (option -v). Sent and received
     datagrams are two sequences: their common order is not defined to the
     microsecond.
  B  uplinks: the log of the gateway and the CSV file of the tool have the same
     uplinks in the same order, with the same class, answers and radio_busy.
  C  events: the class that ChirpStack gets from the gateway bridge is the class of
     the tool. ChirpStack and the bridge are the work of other people.
  D  numbers without a verdict: clocks, p and p2.

The result is a table on the standard output, and the file validation.csv in the
folder. Exit code: 0 no difference, 1 a difference in A to C, 2 an error.
Only the standard library is necessary.
"""

import argparse
import csv
import itertools
import json
import pathlib
import re
import subprocess
import sys
from collections.abc import Iterator

from model import p_samples_us, to_us

SENT, RECEIVED = "sent", "received"
OK = 1  # TxAckStatus of the ChirpStack API

# --- Files ----------------------------------------------------------------


def read_csv(path: pathlib.Path) -> list[dict]:
    with path.open(newline="", encoding="ascii") as handle:
        rows = list(csv.DictReader(handle, restval=None))
    for number, row in enumerate(rows, 1):
        if None in row or None in row.values():
            raise ValueError(f"{path}: wrong number of columns in the data line {number}")
    return rows


def read_verbose(text: str) -> list[dict]:
    """The output of -v. A line without a token keeps its text, so it is a difference."""
    packets = []
    for line in text.splitlines():
        match = re.fullmatch(r" *-?\d+\.\d{6} ([A-Z_]+) +\S+ > (\S+) token=([0-9a-f]{4})( .*)?", line)
        if match:
            direction = SENT if match[2].endswith(":1700") else RECEIVED
            packets.append({"direction": direction, "type": match[1], "token": match[3]})
        else:
            packets.append({"direction": RECEIVED, "type": line.strip(), "token": ""})
    return packets


# --- Protobuf -------------------------------------------------------------


def read_varint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if at >= len(data) or shift > 63:
            raise ValueError("protobuf: wrong number")
        value |= (data[at] & 0x7F) << shift
        shift += 7
        at += 1
        if data[at - 1] < 0x80:
            return value, at


def fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    """(number, content) of each field: a whole number, or bytes."""
    at = 0
    while at < len(data):
        key, at = read_varint(data, at)
        kind = key & 7
        if kind == 0:
            content, at = read_varint(data, at)
        elif kind in (1, 2, 5):
            size = {1: 8, 5: 4}.get(kind)
            if size is None:
                size, at = read_varint(data, at)
            if size > len(data) - at:
                raise ValueError("protobuf: the message is cut")
            content = data[at : at + size]
            at += size
        else:
            raise ValueError(f"protobuf: unknown type {kind}")
        yield key >> 3, content


def one(data: bytes, *path: int) -> int | bytes:
    """Follow the numbers of the fields to one content."""
    content: int | bytes = data
    for number in path:
        found = [value for key, value in fields(content) if key == number] if isinstance(content, bytes) else []
        if len(found) != 1:
            raise ValueError(f"protobuf: {len(found)} fields with the number {number}, expected 1")
        content = found[0]
    return content


def many(data: bytes, number: int) -> list[bytes]:
    return [value for key, value in fields(data) if key == number and isinstance(value, bytes)]


# --- Events ---------------------------------------------------------------


def read_command(content: bytes, rx1_delay_s: int) -> tuple[int, int, list[str]]:
    """DownlinkFrame: number of the downlink, tmst of the uplink, and the window of each order."""
    windows = []
    contexts = set()
    for item in many(content, 5):
        delay = one(item, 3, 6, 2, 1, 1)  # tx_info, timing, delay, delay, seconds
        if delay not in (rx1_delay_s, rx1_delay_s + 1):
            raise ValueError(f"an order with a delay of {delay} s")
        windows.append("RX1" if delay == rx1_delay_s else "RX2")
        contexts.add(one(item, 3, 7))  # tx_info, context
    if len(contexts) != 1:
        raise ValueError(f"a downlink with {len(contexts)} contexts")
    context = contexts.pop()
    if not isinstance(context, bytes) or len(context) != 4:
        raise ValueError("a context that is not a tmst")
    return one(content, 3), int.from_bytes(context, "big"), windows


def read_answer(content: bytes, windows: dict[int, list[str]]) -> tuple[int, str]:
    """DownlinkTxAck: number of the downlink, and the class: the window with the status OK."""
    number = one(content, 2)
    if number not in windows:
        raise ValueError(f"an answer to the unknown downlink {number}")
    statuses = [dict(fields(item)).get(1, 0) for item in many(content, 5)]
    if len(statuses) != len(windows[number]):
        raise ValueError(f"the downlink {number} has {len(windows[number])} orders and {len(statuses)} answers")
    accepted = [window for window, status in zip(windows[number], statuses, strict=True) if status == OK]
    if len(accepted) > 1:
        raise ValueError(f"the downlink {number} was accepted two times")
    return number, accepted[0] if accepted else "LOST"


def read_events(text: str, rx1_delay_s: int) -> tuple[dict[int, int], list[tuple[int, str]]]:
    """The file of 'bench.sh events': {downlink: tmst of the uplink}, [(downlink, class)]."""
    orders: dict[int, int] = {}
    windows: dict[int, list[str]] = {}
    answers = []
    for line in text.splitlines():
        parts = line.split(" ")
        if len(parts) != 3:
            raise ValueError(f"events: not three parts: '{line}'")
        content = bytes.fromhex(parts[2])
        if parts[1].endswith("/command/down"):
            number, tmst, windows_of_order = read_command(content, rx1_delay_s)
            if number in orders:
                raise ValueError(f"events: two downlinks with the number {number}")
            orders[number], windows[number] = tmst, windows_of_order
        elif parts[1].endswith("/event/ack"):
            answers.append(read_answer(content, windows))
        else:
            raise ValueError(f"events: unknown topic {parts[1]}")
    return orders, answers


# --- Comparisons ----------------------------------------------------------


def compare_packets(log: list[dict], shown: list[dict]) -> list[str]:
    differences = [] if log and shown else ["no packets"]
    for direction in (SENT, RECEIVED):
        left, right = (
            [f"{packet['type']} {packet['token']}" for packet in packets if packet["direction"] == direction]
            for packets in (log, shown)
        )
        for number, (a, b) in enumerate(itertools.zip_longest(left, right, fillvalue="nothing"), 1):
            if a != b:
                differences.append(f"datagram {number} that the gateway {direction}: log {a}, tool {b}")
    if len(log) != len(shown):
        differences.append(f"log {len(log)} datagrams, tool {len(shown)}")
    return differences


# Column of the gateway, column of the tool.
COLUMNS = [
    ("dev_addr", "dev_addr"), ("f_cnt", "f_cnt"), ("tmst", "tmst"), ("result", "class"),
    ("error_rx1", "rx1_answer"), ("error_rx2", "rx2_answer"), ("radio_busy", "radio_busy"),
]  # fmt: skip


def compare_uplinks(gateway: list[dict], tool: list[dict]) -> list[str]:
    differences = [] if gateway and tool else ["no uplinks"]
    for number, (left, right) in enumerate(itertools.zip_longest(gateway, tool), 1):
        if left is None or right is None:
            differences.append(f"uplink {number}: log {left}, tool {right}")
            continue
        wrong = [f"{b}: log '{left[a]}', tool '{right[b]}'" for a, b in COLUMNS if left[a] != right[b]]
        if right["complete"] != "1":
            wrong.append(f"complete: tool '{right['complete']}', and the capture has a datagram after the last window")
        if wrong:
            differences.append(f"uplink {number}: {'; '.join(wrong)}\n    log  {left}\n    tool {right}")
    return differences


def compare_events(events: tuple[dict[int, int], list[tuple[int, str]]], tool: list[dict], loss: bool) -> list[str]:
    """With loss, a TX_ACK or an order can be lost in the network. Then an event or an order is missing."""
    orders, answers = events
    differences = [] if answers and tool else ["no events or no uplinks"]
    classes = {int(row["tmst"]): row["class"] for row in tool}
    with_order = {int(row["tmst"]) for row in tool if row["rx1_answer"] or row["rx2_answer"]}
    commanded = set(orders.values())
    answered = {orders[number] for number, _ in answers}

    for number, expected in answers:
        found = classes.get(orders[number], "no uplink")
        if found != expected:
            differences.append(f"uplink with tmst {orders[number]}: event {expected}, tool {found}")
    if len(answers) != len(answered):
        differences.append(f"{len(answers)} answers for {len(answered)} uplinks")
    if len(orders) != len(commanded):
        differences.append(f"{len(orders)} downlinks for {len(commanded)} uplinks")
    for tmst in sorted(commanded - classes.keys() - answered):
        differences.append(f"uplink with tmst {tmst}: ChirpStack sent an order, and the tool has no uplink")
    for tmst in sorted(with_order - commanded):
        differences.append(f"uplink with tmst {tmst}: the tool has an order that ChirpStack did not send")
    if not loss:
        for tmst in sorted((with_order & commanded) - answered):
            differences.append(f"uplink with tmst {tmst}: the tool has an order, and no event came")
        for tmst in sorted((commanded & classes.keys()) - with_order - answered):
            differences.append(f"uplink with tmst {tmst}: ChirpStack sent an order that the tool does not have")
    return differences


# --- Numbers --------------------------------------------------------------


def lead_differences_us(gateway: list[dict], tool: list[dict]) -> list[int]:
    """Lead time that the gateway calculated, minus the lead time from the capture."""
    differences = []
    for left, right in zip(gateway, tool, strict=False):
        for window in ("rx1", "rx2"):
            if left[f"lead_us_{window}"] and right[f"{window}_margin_ms"]:
                lead = to_us(right[f"{window}_margin_ms"]) + to_us(right["m_ms"])
                differences.append(int(left[f"lead_us_{window}"]) - lead)
    return differences


def clock_spread_us(tool: list[dict]) -> int:
    """Largest minus smallest value of (time of the capture - tmst). A jump of a clock shows here."""
    offsets = [0]
    for before, after in itertools.pairwise(tool):
        ticks = (int(after["tmst"]) - int(before["tmst"])) % 2**32
        time = to_us(after["time_s"] + "e3") - to_us(before["time_s"] + "e3")
        offsets.append(offsets[-1] + time - ticks)
    return max(offsets) - min(offsets)


def p2_samples_us(tool: list[dict], round_trip_us: int) -> list[int]:
    return [
        to_us(row["rx2_arrival_ms"]) - to_us(row["rx1_arrival_ms"]) - round_trip_us
        for row in tool
        if row["rx1_arrival_ms"] and row["rx2_arrival_ms"]
    ]


def five_numbers(values: list[int]) -> list[int]:
    """Minimum, 5 %, 50 %, 95 % and maximum, with the rule of the tool (rank, rounded up)."""
    ordered = sorted(values)
    return [ordered[max(1, (percent * len(ordered) + 99) // 100) - 1] for percent in (0, 5, 50, 95, 100)]


def number_columns(name: str, values: list[int]) -> dict:
    texts = [f"{value / 1000:.3f}" for value in five_numbers(values)] if values else [""] * 5
    return {f"{name}_{part}_ms": text for part, text in zip(("min", "5", "50", "95", "max"), texts, strict=True)}


# --- One run --------------------------------------------------------------


def check_run(base: pathlib.Path, program: pathlib.Path) -> tuple[dict, dict[str, list[str]]]:
    """The line of validation.csv, and the differences of each comparison."""

    def file(suffix: str) -> pathlib.Path:
        return base.with_name(base.name + suffix)

    env = json.loads(file(".json").read_text(encoding="utf-8"))
    gateway, tool = read_csv(file(".gateway.csv")), read_csv(file(".tool.csv"))
    verbose = subprocess.run([program, "-v", "-r", file(".pcap")], check=True, capture_output=True, text=True)
    events = read_events(file(".events.txt").read_text(encoding="ascii"), env["rx1_delay_s"])
    log = read_csv(file(".packets.csv"))

    differences = {
        "packets": compare_packets(log, read_verbose(verbose.stdout)),
        "uplinks": compare_uplinks(gateway, tool),
        "events": compare_events(events, tool, env["loss_pct"] > 0),
    }
    if len(gateway) != env["uplinks"]:
        differences["uplinks"].append(f"the run has {env['uplinks']} uplinks, and the log {len(gateway)}")

    round_trip = to_us(str(env["round_trip_ms"]["avg"]))
    classes = [row["class"] for row in tool]
    differences_of_lead = lead_differences_us(gateway, tool)
    leads = five_numbers(differences_of_lead) if differences_of_lead else [""] * 5
    line = {
        "run": base.name, "delay_ms": env["delay_ms"], "loss_pct": env["loss_pct"], "uplinks": len(tool),
        "datagrams": len(log), "events": len(events[1]),
        **{name: classes.count(name) for name in ("RX1", "RX2", "LOST", "NO_ORDER")},
        "radio_busy": sum(row["radio_busy"] == "1" for row in tool),
        **{f"differences_{name}": len(found) for name, found in differences.items()},
        "round_trip_ms": f"{round_trip / 1000:.3f}",
        "lead_min_us": leads[0], "lead_50_us": leads[2], "lead_max_us": leads[4],
        "clock_spread_us": clock_spread_us(tool),
        **number_columns("p", p_samples_us(tool, round_trip)),
        **number_columns("p2", p2_samples_us(tool, round_trip)),
    }  # fmt: skip
    return line, differences


def print_table(lines: list[dict]) -> None:
    columns = list(lines[0])
    # One line for each number, one column for each run: the names are long.
    for name in columns:
        print(f"{name:20}" + "".join(f"{line[name]!s:>11}" for line in lines))


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare the tool with the gateway and with ChirpStack")
    parser.add_argument("folder", type=pathlib.Path)
    parser.add_argument("--tool", type=pathlib.Path, default=pathlib.Path("build/downlinkscope"))
    args = parser.parse_args()

    lines = []
    failed = False
    try:
        files = sorted(args.folder.glob("*.json"), key=lambda path: json.loads(path.read_text("utf-8"))["date"])
        if not files:
            raise ValueError(f"no run in {args.folder}")
        for base in (path.with_suffix("") for path in files):
            line, differences = check_run(base, args.tool.resolve())
            lines.append(line)
            for name, found in differences.items():
                if found:
                    failed = True
                    print(f"{base.name}: {name}: {len(found)} differences. The first one:\n  {found[0]}")
        with (args.folder / "validation.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, list(lines[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(lines)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"validate.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print_table(lines)
    total = sum(line["uplinks"] for line in lines)
    print(f"\n{len(lines)} runs, {total} uplinks: {'DIFFERENT' if failed else 'no difference'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
