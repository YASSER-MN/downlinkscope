#!/usr/bin/env python3
"""validate.py - compare the tool with two independent sources, for each run of a folder.

Usage: validate.py results/<time>-validate [--tool build/downlinkscope]

  A  packets: the log of the gateway has the same datagrams (type, token), in the
     same order, as the tool sees in the capture (option -v). Sent and received
     datagrams are two sequences: their common order is not defined to the
     microsecond.
  B  uplinks: the log of the gateway and the CSV file of the tool have the same
     uplinks in the same order, with the same class, answers and radio_busy. If a frame
     ends 40 to 30 ms before the start of an order, the two can decide differently, and
     both are correct: the column boundary counts these orders (specification, section 9).
     An order with the end OVERWRITTEN or MISSED, or without an end, is a difference.
  C  events: the class and the two answers that ChirpStack gets from the gateway
     bridge are those of the tool. ChirpStack and the bridge are the work of other people.
  D  numbers without a verdict: clocks, p and p2.

The result is a table on the standard output, and the file validation.csv in the
folder. Exit code: 0 no difference, 1 a difference in A to C, 2 an error.
B and C read the stored file NAME.tool.csv; only A starts the program of --tool.
Only the standard library is necessary.
"""

import argparse
import collections
import csv
import itertools
import json
import math
import pathlib
import re
import subprocess
import sys
from collections.abc import Iterator

from measures import (
    clock_spread_us,
    five_numbers,
    lead_differences_us,
    number_columns,
    p2_samples_us,
    p_samples_us,
    read_csv,
    to_us,
)

SENT, RECEIVED = "sent", "received"
# TxAckStatus of the ChirpStack API, with the texts of the tool. 0 is IGNORED: the
# bridge did not send this order. The tool writes NONE for an accepted order.
STATUSES = [
    "", "NONE", "TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER",
    "GPS_UNLOCKED", "QUEUE_FULL", "INTERNAL_ERROR", "DUTY_CYCLE_OVERFLOW",
]  # fmt: skip
OK = 1
# Not an event: the broker sends it when the client is ready (bench.sh events).
READY_TOPIC = "$SYS/broker/version"
# Before the start of an order: the first and the last moment when the gateway can take it from its
# queue (sx1302_hal, a look each 10 ms), and the moment that the tool uses.
FIRST_LOOK_US, LAST_LOOK_US, TOOL_LOOK_US = 40_000, 30_000, 35_000

# --- Files ----------------------------------------------------------------


def read_verbose(text: str) -> list[dict]:
    """The output of -v. A line without a token keeps its text, so it is a difference."""
    packets = []
    for line in text.splitlines():
        match = re.fullmatch(r" *(-?\d+\.\d{6}) ([A-Z_]+) +\S+ > (\S+) token=([0-9a-f]{4})( .*)?", line)
        if match:
            direction = SENT if match[3].endswith(":1700") else RECEIVED
            names = dict(re.findall(r"(\w+)=(\S+)", match[5] or ""))
            packet = {"direction": direction, "type": match[2], "token": match[4]}
            packets.append(packet | {"time_us": to_us(match[1] + "e3"), "fields": names})
        else:
            packets.append({"direction": RECEIVED, "type": line.strip(), "token": "", "time_us": 0, "fields": {}})
    return packets


def malformed_count(text: str) -> int:
    """The last line of the tool: malformed datagrams plus malformed packets."""
    match = re.search(r"downlinkscope: \d+ datagrams, (\d+) malformed.*; \d+ packets, (\d+) malformed", text)
    if match is None:
        raise ValueError("the tool wrote no last line with its counters")
    return int(match[1]) + int(match[2])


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


def read_commands(text: str) -> list[tuple[tuple[int, int], ...]]:
    """The file of 'bench.sh events': for each downlink, (delay in s, spreading factor) of each order.
    The server gives all its orders to the bridge at once, also those that the gateway never gets."""
    found = []
    for line in text.splitlines():
        parts = line.split(" ")
        if len(parts) == 3 and parts[1].endswith("/command/down"):
            items = many(bytes.fromhex(parts[2]), 5)
            # tx_info, then: timing, delay, delay, seconds. And: modulation, lora, spreading factor
            found.append(tuple((one(item, 3, 6, 2, 1, 1), one(item, 3, 3, 3, 2)) for item in items))
    return found


def read_answer(content: bytes, windows: dict[int, list[str]]) -> tuple[int, str, dict[str, str]]:
    """DownlinkTxAck: number of the downlink, class (the window with the status OK), and the
    answer for each window, with the texts of the tool."""
    number = one(content, 2)
    if number not in windows:
        raise ValueError(f"an answer to the unknown downlink {number}")
    statuses = [dict(fields(item)).get(1, 0) for item in many(content, 5)]
    if len(statuses) != len(windows[number]):
        raise ValueError(f"the downlink {number} has {len(windows[number])} orders and {len(statuses)} answers")
    if any(status not in range(len(STATUSES)) for status in statuses):
        raise ValueError(f"the downlink {number} has an unknown status: {statuses}")
    accepted = [window for window, status in zip(windows[number], statuses, strict=True) if status == OK]
    if len(accepted) > 1:
        raise ValueError(f"the downlink {number} was accepted two times")
    texts = {window: STATUSES[status] for window, status in zip(windows[number], statuses, strict=True)}
    return number, accepted[0] if accepted else "LOST", {"RX1": "", "RX2": ""} | texts


def read_events(text: str, rx1_delay_s: int) -> tuple[dict[int, int], list[tuple[int, str, dict[str, str]]]]:
    """The file of 'bench.sh events': {downlink: tmst of the uplink}, and the answers."""
    orders: dict[int, int] = {}
    windows: dict[int, list[str]] = {}
    answers = []
    for line in text.splitlines():
        parts = line.split(" ")
        if len(parts) != 3:
            raise ValueError(f"events: not three parts: '{line}'")
        if parts[1] == READY_TOPIC:
            continue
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
    ("error_rx1", "rx1_answer"), ("error_rx2", "rx2_answer"),
]  # fmt: skip


def radio_of(row: dict) -> str:
    """The end of the accepted order. The older logs have only radio_busy."""
    if "radio" in row:
        return row["radio"]
    if row["result"] not in ("RX1", "RX2"):
        return ""
    return "EMITTING" if row["radio_busy"] == "1" else "SENT"


def compare_radio(gateway: list[dict], tool: list[dict]) -> tuple[list[str], int]:
    """Each side is checked with its own last frame and its own clock: tmst for the gateway, and the
    time of the capture for the tool. The differences, and the number of orders where both sides are
    correct and not equal. An order for RX2 starts 1 s later than one for RX1."""
    orders = []  # start for the gateway, start for the tool, number, airtime, radio, busy
    ticks = 0
    for number, (left, right) in enumerate(zip(gateway, tool, strict=False), 1):
        if number > 1:
            ticks += (int(left["tmst"]) - int(gateway[number - 2]["tmst"])) % 2**32
        if left["result"] in ("RX1", "RX2") and left["result"] == right["class"]:
            window = 1_000_000 if left["result"] == "RX2" else 0
            starts = ticks + window, to_us(right["time_s"] + "e3") + window
            orders.append((*starts, number, int(left["airtime_us"]), left["radio"], right["radio_busy"] == "1"))
    wrong = {}  # number of the uplink: the first reason
    end = -math.inf  # of the last frame that this side transmitted
    for start, _, number, airtime, radio, _ in sorted(orders):
        possible = {"EMITTING": end > start - FIRST_LOOK_US, "SENT": end <= start - LAST_LOOK_US}
        if not possible.get(radio, False):
            wrong[number] = f"uplink {number}: radio: log '{radio}', and its last frame ends {end - start} us after the start"
        if radio == "SENT":
            end = start + airtime
    end = -math.inf
    for _, start, number, airtime, _, busy in sorted(orders, key=lambda order: order[1]):
        if busy != (end > start - TOOL_LOOK_US):
            text = f"uplink {number}: radio_busy: tool {busy}, and its last frame ends {end - start} us after the start"
            wrong.setdefault(number, text)
        if not busy:
            end = start + airtime
    boundary = sum(number not in wrong and busy != (radio == "EMITTING") for _, _, number, _, radio, busy in orders)
    return [wrong[number] for number in sorted(wrong)], boundary


def compare_uplinks(gateway: list[dict], tool: list[dict]) -> list[str]:
    differences = [] if gateway and tool else ["no uplinks"]
    has_radio = bool(gateway) and "radio" in gateway[0]
    for number, (left, right) in enumerate(itertools.zip_longest(gateway, tool), 1):
        if left is None or right is None:
            differences.append(f"uplink {number}: log {left}, tool {right}")
            continue
        columns = COLUMNS if has_radio else [*COLUMNS, ("radio_busy", "radio_busy")]
        wrong = [f"{b}: log '{left[a]}', tool '{right[b]}'" for a, b in columns if left[a] != right[b]]
        if right["complete"] != "1":
            wrong.append(f"complete: tool '{right['complete']}', and the capture has a datagram after the last window")
        if wrong:
            differences.append(f"uplink {number}: {'; '.join(wrong)}\n    log  {left}\n    tool {right}")
    return differences + (compare_radio(gateway, tool)[0] if has_radio else [])


def compare_events(
    events: tuple[dict[int, int], list[tuple[int, str, dict[str, str]]]], tool: list[dict], loss_pct: float
) -> list[str]:
    """With loss, a TX_ACK or an order can be lost in the network. Then an event or an order is missing."""
    orders, answers = events
    loss = loss_pct > 0
    differences = [] if answers and tool else ["no events or no uplinks"]
    uplinks = {int(row["tmst"]): row for row in tool}
    with_order = {int(row["tmst"]) for row in tool if row["rx1_answer"] or row["rx2_answer"]}
    commanded = set(orders.values())
    answered = {orders[number] for number, _, _ in answers}
    if len(uplinks) != len(tool):
        differences.append(f"{len(tool)} uplinks with {len(uplinks)} values of tmst")

    for number, expected, texts in answers:
        row = uplinks.get(orders[number])
        if row is None:
            differences.append(f"uplink with tmst {orders[number]}: event {expected}, tool no uplink")
            continue
        columns = {"class": expected, "rx1_answer": texts["RX1"], "rx2_answer": texts["RX2"]}
        wrong = [f"{name}: event '{text}', tool '{row[name]}'" for name, text in columns.items() if row[name] != text]
        if wrong:
            differences.append(f"uplink with tmst {orders[number]}: {'; '.join(wrong)}")
    several = collections.Counter(orders[number] for number, _, _ in answers)
    differences += [f"uplink with tmst {tmst}: {count} answers" for tmst, count in sorted(several.items()) if count > 1]
    several = collections.Counter(orders.values())
    differences += [f"uplink with tmst {tmst}: {count} downlinks" for tmst, count in sorted(several.items()) if count > 1]
    for tmst in sorted(commanded - uplinks.keys() - answered):
        differences.append(f"uplink with tmst {tmst}: ChirpStack sent an order, and the tool has no uplink")
    for tmst in sorted(with_order - commanded):
        differences.append(f"uplink with tmst {tmst}: the tool has an order that ChirpStack did not send")
    if loss:
        # Not one event for each uplink, but not any number: the last TX_ACK or the
        # order for RX2 before it is lost. The limit is the mean plus 5 deviations.
        missing = len((with_order & commanded) - answered)
        part = 1 - (1 - loss_pct / 100) ** 2
        limit = len(with_order) * part + 5 * math.sqrt(len(with_order) * part * (1 - part))
        if missing > limit:
            differences.append(f"{missing} of {len(with_order)} uplinks with an order have no event, limit {limit:.0f}")
    else:
        for tmst in sorted((with_order & commanded) - answered):
            differences.append(f"uplink with tmst {tmst}: the tool has an order, and no event came")
        for tmst in sorted((commanded & uplinks.keys()) - with_order - answered):
            differences.append(f"uplink with tmst {tmst}: ChirpStack sent an order that the tool does not have")
    return differences


def token_case(
    packets: list[dict], differences: dict[str, list[str]], rx1_delay_s: int, round_trip_us: int
) -> str | None:
    """Do two open orders with one token explain all the differences? Then the gateway bridge gave the
    answer of one order to the other one (fact F16), and the tool is not the cause. The run is
    not good in each case. packets: from read_verbose(). The result: the reason, or None.

    An order is open at the bridge until its last TX_ACK arrives there. The capture is at the gateway, so
    the next order was sent before this moment if it comes less than one round trip after the TX_ACK."""
    if not differences["events"] or any(found for name, found in differences.items() if name != "events"):
        return None
    wrong = set()
    for text in differences["events"]:
        match = re.match(r"uplink with tmst (\d+): ", text)
        if match is None:
            return None
        wrong.add(int(match[1]))
    names: dict[int, str] = {}  # tmst of an uplink: device and counter
    open_orders: dict[str, dict[int, list[int]]] = {}  # token: {uplink: [first order, last order or answer]}
    for packet in packets:
        fields, token, time = packet["fields"], packet["token"], packet["time_us"]
        if packet["type"] == "PUSH_DATA" and "addr" in fields:
            names[int(fields["tmst"])] = f"{fields['addr']}/{fields['fcnt']}"
        elif packet["type"] == "PULL_RESP" and fields.get("tmst", "none") != "none":
            for delay in (rx1_delay_s, rx1_delay_s + 1):
                uplink = (int(fields["tmst"]) - delay * 10**6) % 2**32
                if uplink in names:
                    open_orders.setdefault(token, {}).setdefault(uplink, [time, time])[1] = time
        elif packet["type"] == "TX_ACK" and token in open_orders:
            last = max(open_orders[token].values(), key=lambda times: times[1])
            last[1] = time
    for token, uplinks in open_orders.items():
        for left, right in itertools.combinations(sorted(uplinks, key=lambda uplink: uplinks[uplink]), 2):
            if wrong <= {left, right} and uplinks[right][0] - uplinks[left][1] < round_trip_us:
                return f"token case (F16): the token {token} for {names[left]} and {names[right]}"
    return None


# --- One run --------------------------------------------------------------


def check_run(base: pathlib.Path, program: pathlib.Path) -> tuple[dict, dict[str, list[str]], dict]:
    """The line of validation.csv, the differences of each comparison, and the texts for the reason of a
    refused run: the packets of the capture, the file of the events and the token case."""

    def file(suffix: str) -> pathlib.Path:
        return base.with_name(base.name + suffix)

    env = json.loads(file(".json").read_text(encoding="utf-8"))
    gateway, tool = read_csv(file(".gateway.csv")), read_csv(file(".tool.csv"))
    verbose = subprocess.run([program, "-v", "-r", file(".pcap")], check=True, capture_output=True, text=True)
    events_text = file(".events.txt").read_text(encoding="ascii")
    events = read_events(events_text, env["rx1_delay_s"])
    log = read_csv(file(".packets.csv"))
    packets = read_verbose(verbose.stdout)

    differences = {
        "packets": compare_packets(log, packets),
        "uplinks": compare_uplinks(gateway, tool),
        "events": compare_events(events, tool, env["loss_pct"]),
    }
    if len(gateway) != env["uplinks"]:
        differences["uplinks"].append(f"the run has {env['uplinks']} uplinks, and the log {len(gateway)}")

    round_trip = to_us(str(env["round_trip_ms"]["avg"]))
    classes = [row["class"] for row in tool]
    ends = [radio_of(row) for row in gateway]
    differences_of_lead = lead_differences_us(gateway, tool)
    leads = five_numbers(differences_of_lead) if differences_of_lead else [""] * 5
    line = {
        "run": base.name, "delay_ms": env["delay_ms"], "loss_pct": env["loss_pct"], "uplinks": len(tool),
        "datagrams": len(log), "events": len(events[1]),
        "events_missing": sum(row["class"] != "NO_ORDER" for row in tool) - len(events[1]),
        **{name: classes.count(name) for name in ("RX1", "RX2", "LOST", "NO_ORDER")},
        "radio_busy": sum(row["radio_busy"] == "1" for row in tool),
        **{name.lower(): ends.count(name) for name in ("SENT", "OVERWRITTEN", "MISSED")},
        "boundary": compare_radio(gateway, tool)[1] if gateway and "radio" in gateway[0] else 0,
        **{f"differences_{name}": len(found) for name, found in differences.items()},
        "malformed": malformed_count(verbose.stderr),
        "round_trip_ms": f"{round_trip / 1000:.3f}",
        "lead_min_us": leads[0], "lead_50_us": leads[2], "lead_max_us": leads[4],
        "clock_spread_us": clock_spread_us(tool),
        **number_columns("p", p_samples_us(tool, round_trip)),
        **number_columns("p2", p2_samples_us(tool, round_trip)),
    }  # fmt: skip
    return line, differences, {
        "packets": packets,
        "events": events_text,
        "token_case": token_case(packets, differences, env["rx1_delay_s"], round_trip),
    }  # fmt: skip


def table(lines: list[dict]) -> list[str]:
    """One line for each number, one column for each run: the names are long."""
    widths = [2 + max(len(str(value)) for value in line.values()) for line in lines]
    return [
        f"{name:20}" + "".join(f"{line[name]!s:>{width}}" for line, width in zip(lines, widths, strict=True))
        for name in lines[0]
    ]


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
        names = {path.stem for path in files}
        for suffix in (".pcap", ".tool.csv", ".gateway.csv", ".packets.csv", ".events.txt"):
            for path in args.folder.glob(f"*{suffix}"):
                if path.name.removesuffix(suffix) not in names:
                    raise ValueError(f"{path} belongs to no .json file")
        for base in (path.with_suffix("") for path in files):
            line, differences, details = check_run(base, args.tool.resolve())
            lines.append(line)
            if details["token_case"]:
                print(f"{base.name}: {details['token_case']}")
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

    print("\n".join(table(lines)))
    total = sum(line["uplinks"] for line in lines)
    print(f"\n{len(lines)} runs, {total} uplinks: {'DIFFERENT' if failed else 'no difference'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
