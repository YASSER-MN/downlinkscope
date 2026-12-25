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

With two gateways, the log has a column "gateway", and each one is compared alone: its counter, its radio and
its datagrams. The class COPY (specification, section 13) is calculated again from the log. An uplink that a
half-duplex gateway did not hear is only in the log (NOT_RECEIVED).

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
import typing
from collections.abc import Iterator

from measures import (
    GATEWAYS,
    RoundTrip,
    clock_spread_us,
    five_numbers,
    lead_differences_us,
    number_columns,
    of_gateway,
    p2_samples_us,
    p_samples_us,
    read_csv,
    refusal_way_us,
    round_trips_us,
    to_us,
)

SENT, RECEIVED = "sent", "received"
SECOND = ("tts", "tts-full-rtt")  # RUN.json has one of these values in "server" for The Things Stack
# TxAckStatus of the ChirpStack API, with the texts of the tool. 0 is IGNORED: the
# bridge did not send this order. The tool writes NONE for an accepted order.
STATUSES = [
    "", "NONE", "TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER",
    "GPS_UNLOCKED", "QUEUE_FULL", "INTERNAL_ERROR", "DUTY_CYCLE_OVERFLOW",
]  # fmt: skip
OK = 1
# Not an event: the broker sends it when the client is ready (bench.sh events).
READY_TOPIC = "$SYS/broker/version"
EMPTY_CAPTURE_BYTES = 24  # the header of a pcap file
# Before the start of an order: the first and the last moment when the gateway can take it from its
# queue (sx1302_hal, a look each 10 ms), and the moment that the tool uses.
FIRST_LOOK_US, LAST_LOOK_US, TOOL_LOOK_US = 40_000, 30_000, 35_000

# --- Files ----------------------------------------------------------------


def read_verbose(text: str) -> list[dict]:
    """The output of -v. A line without a token keeps its text, so it is a difference. Only the datagrams of a
    gateway have its EUI ("gw="): its address gives the EUI of the others."""
    packets = []
    gateways: dict[str, str] = {}  # address and port: EUI
    for line in text.splitlines():
        match = re.fullmatch(r" *(-?\d+\.\d{6}) ([A-Z_]+) +(\S+) > (\S+) token=([0-9a-f]{4})( .*)?", line)
        if match:
            direction = SENT if match[4].endswith(":1700") else RECEIVED
            address = match[3] if direction == SENT else match[4]
            names = dict(re.findall(r"(\w+)=(\S+)", match[6] or ""))
            if direction == SENT and "gw" in names:
                gateways[address] = names["gw"]
            packet = {"direction": direction, "type": match[2], "token": match[5], "gateway": gateways.get(address, "")}
            packets.append(packet | {"time_us": to_us(match[1] + "e3"), "fields": names})
        else:
            packet = {"direction": RECEIVED, "type": line.strip(), "token": "", "gateway": ""}
            packets.append(packet | {"time_us": 0, "fields": {}})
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


def read_event_gateways(text: str) -> tuple[dict[int, str], list[str]]:
    """The gateways in the topics of the same file: {downlink: EUI}, and one EUI for each answer."""
    orders, answers = {}, []
    for line in text.splitlines():
        match = re.match(r"\S+ \S+/gateway/([0-9a-f]{16})/(command/down|event/ack) (\S+)$", line)
        if match and match[2] == "command/down":
            orders[one(bytes.fromhex(match[3]), 3)] = match[1]
        elif match:
            answers.append(match[1])
    return orders, answers


# --- Comparisons ----------------------------------------------------------


def by_gateway(*tables: list[dict]) -> Iterator[tuple[str, tuple[list[dict], ...]]]:
    """The rows of each gateway. The first table is a log: without a column "gateway", it has only one gateway, and
    the name is empty."""
    if not tables[0] or "gateway" not in tables[0][0]:
        yield "", tables
        return
    for name in sorted({row["gateway"] for rows in tables for row in rows}):
        yield name, tuple([row for row in rows if row["gateway"] == name] for rows in tables)


def compare_packets(log: list[dict], shown: list[dict]) -> list[str]:
    differences = [] if log and shown else ["no packets"]
    for (name, tables), direction in itertools.product(by_gateway(log, shown), (SENT, RECEIVED)):
        left, right = (
            [f"{packet['type']} {packet['token']}" for packet in packets if packet["direction"] == direction]
            for packets in tables
        )
        gateway = f"the gateway {name}" if name else "the gateway"
        for number, (a, b) in enumerate(itertools.zip_longest(left, right, fillvalue="nothing"), 1):
            if a != b:
                differences.append(f"datagram {number} that {gateway} {direction}: log {a}, tool {b}")
    if len(log) != len(shown):
        differences.append(f"log {len(log)} datagrams, tool {len(shown)}")
    return differences


# Column of the gateway, column of the tool.
COLUMNS = [
    ("dev_addr", "dev_addr"), ("f_cnt", "f_cnt"), ("tmst", "tmst"), ("class", "class"),
    ("error_rx1", "rx1_answer"), ("error_rx2", "rx2_answer"),
]  # fmt: skip
CLASSES = ("RX1", "RX2", "LOST", "NO_ORDER")  # the best one first


def received_rows(log: list[dict]) -> list[dict]:
    """The uplinks that the gateways heard, with the class that the tool must have. The log has one line of each
    gateway for each transmission, one after the other. The best result of the lines of a transmission is the class
    of the frame, and the first line that has it keeps it. The others are a COPY (specification, section 13)."""
    transmissions: list[list[dict]] = []
    for row in log:
        last = transmissions[-1] if transmissions else []
        same = [other for other in last if (other["dev_addr"], other["f_cnt"]) == (row["dev_addr"], row["f_cnt"])]
        if not same or "gateway" not in row or any(other["gateway"] == row["gateway"] for other in same):
            transmissions.append([])
        transmissions[-1].append(row)
    found = []
    for rows in transmissions:
        heard = [row for row in rows if row["result"] != "NOT_RECEIVED"]
        best = min(heard, key=lambda row: CLASSES.index(row["result"]), default=None)  # the first one if several
        found += [row | {"class": row["result"] if row is best else "COPY"} for row in heard]
    return found


def expected_lines(env: dict) -> int:
    """The number of lines in the log: each gateway, and each repetition of a frame."""
    return env["uplinks"] * (2 if "second_delay_ms" in env else 1) * (1 + env.get("repeat", 0))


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
        if left["result"] in ("RX1", "RX2") and right["class"] in (left["result"], "COPY"):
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


def compare_uplinks(log: list[dict], tool: list[dict]) -> list[str]:
    differences = []
    for name, (left, right) in by_gateway(received_rows(log), tool):
        found = compare_one_gateway(left, right)
        differences += [f"gateway {name}: {text}" for text in found] if name else found
    return differences


def compare_one_gateway(gateway: list[dict], tool: list[dict]) -> list[str]:
    """gateway: from received_rows()."""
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


class Uplink(typing.NamedTuple):
    """The counter of a gateway starts at any value, so tmst alone is not enough with two gateways."""

    tmst: int
    gateway: str = ""  # empty: the run has one gateway

    def __str__(self) -> str:
        return f"{self.tmst} of {self.gateway}" if self.gateway else str(self.tmst)


def compare_events(
    events: tuple[dict[int, int], list[tuple[int, str, dict[str, str]]]], tool: list[dict], loss_pct: float,
    gateways: tuple[dict[int, str], list[str]] | None = None,
) -> list[str]:  # fmt: skip
    """With loss, a TX_ACK or an order can be lost in the network. Then an event or an order is missing.
    gateways: from read_event_gateways(), for a run with two gateways. An uplink is then its tmst and its EUI."""
    answers = events[1]
    names = gateways[0] if gateways else {}
    orders = {number: Uplink(tmst, names.get(number, "")) for number, tmst in events[0].items()}

    def uplink_of(row: dict) -> Uplink:
        return Uplink(int(row["tmst"]), row["gateway"] if gateways else "")

    loss = loss_pct > 0
    differences = [] if answers and tool else ["no events or no uplinks"]
    uplinks = {uplink_of(row): row for row in tool}
    with_order = {uplink_of(row) for row in tool if row["rx1_answer"] or row["rx2_answer"]}
    commanded = set(orders.values())
    answered = {orders[number] for number, _, _ in answers}
    if len(uplinks) != len(tool):
        differences.append(f"{len(tool)} uplinks with {len(uplinks)} values of tmst")
    for (number, _, _), eui in zip(answers, gateways[1] if gateways else [], strict=bool(gateways)):
        if eui != orders[number].gateway:
            differences.append(f"uplink with tmst {orders[number]}: the answer came from the gateway {eui}")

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
    packets: list[dict], differences: dict[str, list[str]], rx1_delay_s: int, round_trip_us: RoundTrip
) -> str | None:
    """Do two open orders with one token explain all the differences? Then the gateway bridge gave the
    answer of one order to the other one (fact F16), and the tool is not the cause. The run is
    not good in each case. packets: from read_verbose(). The result: the reason, or None.

    An order is open at the bridge until its last TX_ACK arrives there. The capture is at the gateway, so
    the next order was sent before this moment if it comes less than one round trip after the TX_ACK. The
    bridge has one list of tokens for all the gateways: the TX_ACK takes one direction of its gateway, and
    the order one direction of the other gateway."""
    if not differences["events"] or any(found for name, found in differences.items() if name != "events"):
        return None
    wrong = set()
    for text in differences["events"]:
        match = re.match(r"uplink with tmst (\d+)(?: of ([0-9a-f]{16}))?: ", text)
        if match is None:
            return None
        wrong.add(Uplink(int(match[1]), match[2] or ""))
    has_names = isinstance(round_trip_us, dict) or any(uplink.gateway for uplink in wrong)
    names: dict[Uplink, str] = {}  # device and counter
    open_orders: dict[str, dict[Uplink, list[int]]] = {}  # token: {uplink: [first order, last order or answer]}
    for packet in packets:
        fields, token, time = packet["fields"], packet["token"], packet["time_us"]
        gateway = packet["gateway"] if has_names else ""
        if packet["type"] == "PUSH_DATA" and "addr" in fields:
            names[Uplink(int(fields["tmst"]), gateway)] = f"{fields['addr']}/{fields['fcnt']}"
        elif packet["type"] == "PULL_RESP" and fields.get("tmst", "none") != "none":
            for delay in (rx1_delay_s, rx1_delay_s + 1):
                uplink = Uplink((int(fields["tmst"]) - delay * 10**6) % 2**32, gateway)
                if uplink in names:
                    open_orders.setdefault(token, {}).setdefault(uplink, [time, time])[1] = time
        elif packet["type"] == "TX_ACK":
            own = [times for uplink, times in open_orders.get(token, {}).items() if uplink.gateway == gateway]
            if own:
                max(own, key=lambda times: times[1])[1] = time
    for token, uplinks in open_orders.items():
        for left, right in itertools.combinations(sorted(uplinks, key=lambda uplink: uplinks[uplink]), 2):
            way = (of_gateway(round_trip_us, left.gateway) + of_gateway(round_trip_us, right.gateway)) // 2
            if wrong <= {left, right} and uplinks[right][0] - uplinks[left][1] < way:
                return f"token case (F16): the token {token} for {names[left]} and {names[right]}"
    return None


# --- One run --------------------------------------------------------------


def check_run(base: pathlib.Path, program: pathlib.Path) -> tuple[dict, dict[str, list[str]], dict]:
    """The line of validation.csv, the differences of each comparison, and the texts for the reason of a
    refused run: the packets of the capture, the file of the events (None: this server has none) and the token case."""

    def file(suffix: str) -> pathlib.Path:
        return base.with_name(base.name + suffix)

    env = json.loads(file(".json").read_text(encoding="utf-8"))
    has_events = env.get("server") not in SECOND  # the second server has no MQTT here: the gateway and the tool are the two sources
    gateway, tool = read_csv(file(".gateway.csv")), read_csv(file(".tool.csv"))
    verbose = subprocess.run([program, "-v", "-r", file(".pcap")], check=True, capture_output=True, text=True)
    events_text = file(".events.txt").read_text(encoding="ascii") if has_events else None
    log = read_csv(file(".packets.csv"))
    packets = read_verbose(verbose.stdout)
    round_trip = round_trips_us(env)
    refusal_way = refusal_way_us(env)

    differences = {"packets": compare_packets(log, packets), "uplinks": compare_uplinks(gateway, tool)}
    n_events = n_missing = "none"
    if events_text is not None:
        events = read_events(events_text, env["rx1_delay_s"])
        names = read_event_gateways(events_text) if "second_delay_ms" in env else None
        differences["events"] = compare_events(events, tool, env["loss_pct"], names)
        n_events = len(events[1])
        n_missing = sum(bool(row["rx1_answer"] or row["rx2_answer"]) for row in tool) - n_events
    if env.get("bridge") == "gateway" and (size := file(".gw0.cap").stat().st_size) != EMPTY_CAPTURE_BYTES:
        differences["packets"].append(f"the capture of gw0 has {size} bytes: another bridge took part, or there was no capture")
    if len(gateway) != expected_lines(env):
        differences["uplinks"].append(f"the run has {expected_lines(env)} uplinks, and the log {len(gateway)}")
    not_received = sum(row["result"] == "NOT_RECEIVED" for row in gateway)
    if not_received > 0 and not env.get("half_duplex"):
        differences["uplinks"].append(f"{not_received} uplinks with the result NOT_RECEIVED, and the gateway is not half-duplex")

    classes = [row["class"] for row in tool]
    ends = [radio_of(row) for row in gateway]
    pairs = [tables for _, tables in by_gateway(received_rows(gateway), tool)]
    differences_of_lead = [value for tables in pairs for value in lead_differences_us(*tables)]
    leads = five_numbers(differences_of_lead) if differences_of_lead else [""] * 5
    line = {
        "run": base.name, "delay_ms": env["delay_ms"], "loss_pct": env["loss_pct"], "uplinks": len(tool),
        "datagrams": len(log), "events": n_events, "events_missing": n_missing,
        **{name: classes.count(name) for name in (*CLASSES, "COPY")},
        "not_received": not_received,
        "radio_busy": sum(row["radio_busy"] == "1" for row in tool),
        **{name.lower(): ends.count(name) for name in ("SENT", "OVERWRITTEN", "MISSED")},
        "boundary": sum(compare_radio(*tables)[1] for tables in pairs) if gateway and "radio" in gateway[0] else 0,
        **{f"differences_{name}": len(differences[name]) if name in differences else "none" for name in ("packets", "uplinks", "events")},
        "malformed": malformed_count(verbose.stderr),
        "round_trip_ms": f"{of_gateway(round_trip, GATEWAYS[0]) / 1000:.3f}",
        "lead_min_us": leads[0], "lead_50_us": leads[2], "lead_max_us": leads[4],
        "clock_spread_us": max(clock_spread_us(rows) for _, rows in pairs),
        **number_columns("p", p_samples_us(tool, round_trip, 1 if has_events else 0)),
        **number_columns("p2", p2_samples_us(tool, refusal_way)),
    }  # fmt: skip
    return line, differences, {
        "packets": packets,
        "events": events_text,
        "token_case": token_case(packets, differences, env["rx1_delay_s"], refusal_way) if has_events else None,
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
        for name in ("COPY", "not_received"):  # only for the runs with several gateways or a half-duplex one
            if not any(line[name] for line in lines):
                lines = [{key: value for key, value in line.items() if key != name} for line in lines]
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
